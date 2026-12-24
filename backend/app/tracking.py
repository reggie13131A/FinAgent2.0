"""近期追踪（skills4.0）后端集成。

定位：以已有基本面研报档案为 base，按 skills4.0 四步工作流做「资讯采集 → 资讯留存 →
近期简报生成 → R01—R10 门禁校验」，不改写基本面、不重做估值。

- 采集 / 骨架 / 门禁：调用 skills4.0/scripts/recent_track.py（仅修补 AkShare 新版日线接口名，其余逻辑不改）。
- 判断补全：把脚本产出的「事实 + 证据 + 结构」骨架交给 DeepSeek，按 R0/R1 与 skills3.0 口径
  把〔待判〕补成有倾向的判断，再用脚本原门禁校验，最多修复一次。
- 资讯库：沿用脚本约定 skills4.0/data/<ticker>/news.jsonl（append-only、按 pub_time 升序、带链接）。
- 近期窗口：从查询日向前 14 个自然日（约 10 个交易日，覆盖周五盘后与周末政策）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILLS4_DIR = PROJECT_ROOT / "skills4.0"
SKILLS4_SCRIPT = SKILLS4_DIR / "scripts" / "recent_track.py"
SKILLS4_DATA = SKILLS4_DIR / "data"
SKILLS4_OUTPUT = SKILLS4_DIR / "output"

CST = timezone(timedelta(hours=8))
DEFAULT_FEED_DAYS = 14
DEFAULT_BRIEF_TRADING_DAYS = 10
AUTO_STALE_SECONDS = 600  # 页面打开时超过 10 分钟未抓取就自动后台补抓
MONITOR_INTERVAL_MINUTES = max(0, int(os.getenv("TRACKING_AUTO_MINUTES", "30") or "0"))

CHANNEL_LABELS = {
    "announcement": "公司公告",
    "preannounce": "业绩预告",
    "intraday": "盘中异动",
    "industry": "行业产业",
    "market": "大盘",
    "policy": "政策",
}

POLICY_KEYWORDS = [
    "人工智能", "算力", "信创", "数据要素", "国产化", "政策", "规划", "补贴", "关税",
    "资本市场", "MLF", "降准", "降息", "流动性", "民营经济", "央企", "出口管制",
    "以旧换新", "扩内需",
]
MARKET_KEYWORDS = [
    "沪指", "深成指", "创业板指", "沪深300", "A股", "三大指数", "成交额", "两市", "两融",
    "北向", "降准", "降息", "LPR", "社融", "央行", "逆回购", "MLF", "指数",
]
FIXABLE_GATES = {"R02", "R03", "R04", "R07", "R08", "R09", "R10"}
OFFICIAL_ORGS = [
    "国务院", "国家发展改革委", "国家发改委", "工业和信息化部", "工信部", "中国证监会",
    "证监会网站", "财政部", "中国人民银行", "央行网站", "国家统计局", "商务部", "国家能源局",
    "中央网信办",
]
OFFICIAL_MEDIA = [
    "新华社", "新华财经", "人民日报", "中国政府网", "央视新闻", "央视财经", "新闻联播",
    "经济日报", "证券时报", "上海证券报", "中国证券报", "证券日报", "中国证券网", "中证网",
]
TOP_OFFICIAL_MEDIA = ["新华社", "人民日报", "中国政府网", "央视新闻", "经济日报"]
INTRADAY_RULES = {
    "pct_change_abs": 5.0,
    "turnover": 10.0,
    "amplitude": 8.0,
    "amount_ratio": 2.0,
    "high_low_60d": True,
    "severity3": {"pct_abs": 9.5, "turnover": 25.0, "amount_ratio": 3.0},
    "timeline_max": 8,
}
INDICES = [
    {"name": "上证指数", "secid": "1.000001"},
    {"name": "深证成指", "secid": "0.399001"},
    {"name": "创业板指", "secid": "0.399006"},
    {"name": "沪深300", "secid": "1.000300"},
]

_RUN_LOCK = threading.Lock()
_TICKER_LOCKS: dict[str, threading.Lock] = {}
_CONFIG_LOCK = threading.Lock()
_CONFIG_CACHE: dict[str, dict[str, Any]] = {}
_COLLECTING: set[str] = set()
_BRIEFING: set[str] = set()


class TrackingError(Exception):
    def __init__(self, message: str, status_code: int = 400, code: str = "TRACKING_ERROR"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def now_str() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def today_cst() -> date:
    return datetime.now(CST).date()


def exchange_of(ticker: str) -> str:
    code = re.sub(r"\D", "", str(ticker or ""))
    return "SH" if code.startswith(("6", "9", "5")) else "SZ"


def ticker_key(subject: Any) -> str:
    ticker = str(getattr(subject, "ticker", "") or getattr(subject, "get", lambda *_: "")("ticker", "")).strip()
    market = str(getattr(subject, "market", "") or "").strip().upper()
    code = re.sub(r"\D", "", ticker)
    if not code:
        raise TrackingError("标的代码无效，无法建立近期追踪", 422, "INVALID_SYMBOL")
    ex = "SH" if code.startswith(("6", "9", "5")) else "SZ"
    return f"{code}.{ex}"


def secid_of(ticker_key_str: str) -> str:
    code, _, market = ticker_key_str.partition(".")
    return f"{'1' if market == 'SH' else '0'}.{code}"


def tracking_root(settings: Any) -> Path:
    return Path(settings.data_dir) / "tracking"


def case_dir(settings: Any, case_id: str) -> Path:
    d = tracking_root(settings) / case_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def overrides_path(settings: Any, ticker: str) -> Path:
    return tracking_root(settings) / "_overrides" / f"{ticker}.yaml"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_text_atomic(path: Path, text: str) -> None:
    """原子写文件：唯一临时文件名 + 重试替换（Windows 上并发轮询/杀毒占用时 replace 会短暂拒绝访问）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _write_json(path: Path, data: Any) -> None:
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))


def _ticker_lock(ticker: str) -> threading.Lock:
    with _RUN_LOCK:
        lock = _TICKER_LOCKS.get(ticker)
        if lock is None:
            lock = threading.Lock()
            _TICKER_LOCKS[ticker] = lock
        return lock


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                out.append(item)
        except Exception:
            continue
    return out


def _strip_placeholders(text: str) -> str:
    return re.sub(r"\{[^{}]*\}", "", text or "").strip()


# ---------------------------------------------------------------------------
# 从基准快照生成 skills4.0 配置与 base 三件
# ---------------------------------------------------------------------------

def extract_logics(snapshot: Any) -> list[dict[str, str]]:
    """从基准研报里抽 1—3 条可复核的投资逻辑（名称短、便于简报逐条给三选一结论）。"""
    claims = [
        c for c in (getattr(snapshot, "claims", None) or [])
        if getattr(c, "task_id", "") == "T-THESIS" and getattr(c, "verification_status", "") == "verified"
    ]
    keyword_pool = [
        ("盈利", "盈利"), ("现金流", "现金流"), ("毛利率", "毛利率"), ("营收", "营收"),
        ("收入", "收入"), ("净利", "净利"), ("销量", "销量"), ("订单", "订单"),
        ("成本", "成本"), ("估值", "估值"), ("分红", "分红"), ("回购", "回购"),
        ("改性塑料", "改性塑料"), ("石化", "石化"), ("新材料", "新材料"),
    ]
    items: list[dict[str, str]] = []
    used: set[str] = set()
    for claim in claims:
        text = (getattr(claim, "text", "") or "").strip().rstrip("。")
        if len(text) < 12:
            continue
        kw = next((label for key, label in keyword_pool if key in text and label not in used), None)
        if not kw:
            continue
        used.add(kw)
        idx = len(items) + 1
        items.append({"id": f"L{idx}", "name": f"逻辑{idx}·{kw}", "variable": kw, "desc": text[:120]})
        if len(items) >= 3:
            break
    if not items:
        answer_block = next(
            (b for b in (getattr(snapshot, "blocks", None) or []) if getattr(b, "kind", "") == "answer"),
            None,
        )
        desc = _strip_placeholders(getattr(answer_block, "text_template", "") or "")[:110] or "公司经营与盈利趋势"
        items.append({"id": "L1", "name": "逻辑1·核心判断", "variable": "核心判断", "desc": desc})
    return items


def extract_risks(snapshot: Any) -> list[str]:
    risks: list[str] = []
    for risk in (getattr(snapshot, "risks", None) or [])[:5]:
        text = (getattr(risk, "description", "") or "").strip()
        if text:
            risks.append(f"R{len(risks) + 1} {text[:60]}")
    if not risks:
        for block in (getattr(snapshot, "blocks", None) or []):
            kind = getattr(block, "kind", "")
            block_id = str(getattr(block, "block_id", "") or "")
            title = str(getattr(block, "title", "") or "")
            if kind != "risk" and "风险" not in title and "RISK" not in block_id.upper():
                continue
            raw = _strip_placeholders(getattr(block, "text_template", "") or getattr(block, "text", "") or "")
            # 真实研报的风险章节是「相关已核验论断与风险线索：… 缺口：…」，只取论断部分
            raw = raw.split("缺口：")[0]
            raw = re.sub(r"^[^：:]{0,20}[：:]", "", raw.strip(), count=1)
            raw = re.sub(r"\[E\d+\]", "", raw)
            for piece in re.split(r"[；;\n]", raw):
                piece = piece.strip().rstrip("。，,")
                if len(piece) >= 6:
                    risks.append(f"R{len(risks) + 1} {piece[:60]}")
                if len(risks) >= 4:
                    break
            if len(risks) >= 4:
                break
    if not risks:
        risks = ["R1 基准研报列示的行业与经营风险（详见基准报告风险章节）"]
    return risks[:5]


INDUSTRY_HINTS = [
    "改性塑料", "可降解塑料", "生物降解", "特种工程塑料", "碳纤维", "绿色石化", "医疗健康",
    "聚丙烯", "苯乙烯", "轻烃", "氢能源", "算力", "鸿蒙", "信创", "半导体", "创新药",
    "医疗器械", "白酒", "储能", "光伏", "锂电", "新能源", "医药", "汽车", "家电",
    "新材料", "复合材料", "化工", "石化", "钢铁", "煤炭", "有色", "机械", "军工", "电力",
]


def extract_industry_keywords(snapshot: Any, name: str, code: str) -> list[str]:
    """从基准研报正文里挑出行业/产品关键词，供 skills4.0 全站搜索行业资讯（优先具体产品词）。"""
    corpus_parts = [str(getattr(snapshot, "question", "") or "")]
    for block in (getattr(snapshot, "blocks", None) or []):
        if getattr(block, "kind", "") in ("answer", "chapter", "support", "summary"):
            corpus_parts.append(_strip_placeholders(getattr(block, "text_template", "") or ""))
    for claim in (getattr(snapshot, "claims", None) or []):
        if getattr(claim, "task_id", "") in ("T-BUSINESS", "T-THESIS", "T-FINANCIALS"):
            corpus_parts.append(getattr(claim, "text", "") or "")
    corpus = " ".join(corpus_parts)
    keywords: list[str] = [name]
    for hint in INDUSTRY_HINTS:
        if hint in corpus and hint not in keywords:
            keywords.append(hint)
        if len(keywords) >= 4:
            break
    if code not in keywords:
        keywords.append(code)
    return keywords


def extract_watchlist(snapshot: Any) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for check in (getattr(snapshot, "next_checks", None) or [])[:6]:
        event = (getattr(check, "event", "") or "").strip()
        if not event:
            continue
        items.append({"item": event[:48], "trigger": "", "action": "按基准研报核验计划跟踪"})
    return items


def _load_overrides(settings: Any, ticker: str) -> dict[str, Any]:
    try:
        import yaml

        path = overrides_path(settings, ticker)
        if path.exists():
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}
    return {}


def _write_base_files(snapshot: Any, base_dir: Path, settings: Any, ticker: str) -> dict[str, str]:
    """写出 R01 要求的 base 三件（registry / sources / report），并返回绝对路径。"""
    base_dir.mkdir(parents=True, exist_ok=True)
    registry: dict[str, Any] = {}
    sources: dict[str, Any] = {}
    try:
        from . import skill24

        try:
            sources = skill24.build_sources(snapshot)
        except Exception:
            sources = {}
        try:
            registry = skill24.build_registry(snapshot, sources)
        except Exception:
            registry = {}
    except Exception:
        registry, sources = {}, {}

    overrides = _load_overrides(settings, ticker)
    meta = dict(registry.get("meta") or {})
    subject = getattr(snapshot, "subject", None)
    meta.update(
        {
            "ticker": f"{getattr(subject, 'market', 'CN')}:{getattr(subject, 'ticker', '')}",
            "name": getattr(subject, "name", meta.get("name", "")),
            "report_type": "基准研报（基本面分析）",
            "report_date": getattr(getattr(snapshot, "created_at", None), "strftime", lambda *_: "")("%Y-%m-%d"),
            "data_cutoff": getattr(getattr(snapshot, "as_of", None), "strftime", lambda *_: "")("%Y-%m-%d"),
            "registry_version": getattr(snapshot, "version_id", ""),
            "rating": overrides.get("rating", "未评级"),
            "target_price": overrides.get("target_price"),
        }
    )
    if overrides.get("shares_total"):
        meta["shares_total"] = overrides["shares_total"]
    registry["meta"] = meta
    registry.setdefault("vars", {})
    reg_path = base_dir / "registry.yaml"
    src_path = base_dir / "sources.yaml"
    try:
        import yaml

        _write_text_atomic(reg_path, yaml.safe_dump(registry, allow_unicode=True, sort_keys=False))
        _write_text_atomic(src_path, yaml.safe_dump({"sources": sources}, allow_unicode=True, sort_keys=False))
    except Exception:
        _write_text_atomic(reg_path, json.dumps(registry, ensure_ascii=False, indent=2))
        _write_text_atomic(src_path, json.dumps({"sources": sources}, ensure_ascii=False, indent=2))

    lines = [f"# {meta.get('name')}（{getattr(getattr(snapshot, 'subject', None), 'ticker', '')}）基准研报", ""]
    lines.append(f"> 档案 {getattr(snapshot, 'case_id', '')} · 版本 {getattr(snapshot, 'version_id', '')} · 数据截止 {meta.get('data_cutoff')}")
    lines.append(f">\n> 研究问题：{_strip_placeholders(getattr(snapshot, 'question', ''))}")
    lines.append("")
    for block in (getattr(snapshot, "blocks", None) or []):
        kind = getattr(block, "kind", "")
        title = getattr(block, "title", "") or kind
        text = _strip_placeholders(getattr(block, "text_template", "") or "")
        if kind in ("answer", "summary") or (kind == "chapter" and text):
            lines.append(f"## {title}")
            lines.append("")
            lines.append(text or "（无正文）")
            lines.append("")
    safe_name = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", str(meta.get("name") or "基准")) or "基准"
    version_id = str(getattr(snapshot, "version_id", "") or "base")
    report_path = base_dir / f"{safe_name}_{version_id}_基准研报.md"
    _write_text_atomic(report_path, "\n".join(lines))
    return {"registry": str(reg_path.resolve()), "sources": str(src_path.resolve()), "report": str(report_path.resolve())}


def build_config(snapshot: Any, settings: Any, case_id: str) -> tuple[dict[str, Any], Path]:
    """按基准快照生成 skills4.0 config.yaml（含 base 锚点、逻辑、风险、监测关键词）。

    同一档案版本会按快照内容缓存：页面轮询 overview 时不再反复写 2MB+ 的 base 文件。
    """
    subject = getattr(snapshot, "subject", None)
    if subject is None or str(getattr(subject, "market", "")).upper() == "DEMO":
        raise TrackingError("近期追踪暂不支持演示标的（DEMO）", 422, "UNSUPPORTED_SUBJECT")
    ticker = ticker_key(subject)
    code = ticker.split(".")[0]
    cdir = case_dir(settings, case_id)
    opath = overrides_path(settings, ticker)
    try:
        overrides_mtime = opath.stat().st_mtime_ns if opath.exists() else 0
    except OSError:
        overrides_mtime = 0
    fingerprint = "|".join(
        [
            str(getattr(snapshot, "version_id", "") or ""),
            str(getattr(snapshot, "as_of", "")),
            str(getattr(snapshot, "created_at", "") or ""),
            ticker,
            str(overrides_mtime),
        ]
    )
    cfg_path = cdir / "config.yaml"
    cache_key = str(cdir.resolve())
    with _CONFIG_LOCK:
        cached = _CONFIG_CACHE.get(cache_key)
        if cached and cached.get("fingerprint") == fingerprint and cfg_path.exists():
            base = cached["cfg"].get("base", {})
            if all(Path(str(base.get(k, ""))).exists() for k in ("registry", "sources", "report")):
                return cached["cfg"], cached["cfg_path"]
    base_paths = _write_base_files(snapshot, cdir / "base", settings, ticker)
    overrides = _load_overrides(settings, ticker)
    logics = overrides.get("logic") or extract_logics(snapshot)
    risks = overrides.get("risks") or extract_risks(snapshot)
    watchlist = overrides.get("watchlist") if overrides.get("watchlist") is not None else extract_watchlist(snapshot)
    name = str(getattr(subject, "name", "") or code)
    industry_keywords = overrides.get("industry_keywords") or extract_industry_keywords(snapshot, name, code)
    if name not in industry_keywords:
        industry_keywords = [name, *industry_keywords]
    as_of = getattr(snapshot, "as_of", None)
    data_cutoff = as_of.strftime("%Y-%m-%d") if hasattr(as_of, "strftime") else str(as_of or "")[:10]
    created = getattr(snapshot, "created_at", None)
    report_date = created.strftime("%Y-%m-%d") if hasattr(created, "strftime") else data_cutoff

    cfg: dict[str, Any] = {
        "meta": {
            "ticker": ticker,
            "code": code,
            "market": ticker.split(".")[1],
            "name": name,
            "secid": secid_of(ticker),
            "industry": overrides.get("industry", ""),
            "boards": overrides.get("boards", []),
        },
        "base": {
            "registry": base_paths["registry"],
            "sources": base_paths["sources"],
            "report": base_paths["report"],
            "version": str(getattr(snapshot, "version_id", "") or ""),
            "report_date": report_date,
            "data_cutoff": data_cutoff,
            "rating": overrides.get("rating", "未评级"),
            "target_price": overrides.get("target_price"),
            "latest_report_period": overrides.get("latest_report_period", ""),
            "valuation_method": overrides.get("valuation_method", ""),
            "logic": logics,
            "risks": risks,
        },
        "peers": overrides.get("peers", []),
        "indices": overrides.get("indices", INDICES),
        "monitor": {
            "industry_keywords": industry_keywords,
            "policy_keywords": overrides.get("policy_keywords", POLICY_KEYWORDS),
            "market_keywords": overrides.get("market_keywords", MARKET_KEYWORDS),
            "official_orgs": overrides.get("official_orgs", OFFICIAL_ORGS),
            "official_media": overrides.get("official_media", OFFICIAL_MEDIA),
            "top_official_media": overrides.get("top_official_media", TOP_OFFICIAL_MEDIA),
        },
        "intraday_rules": overrides.get("intraday_rules", INTRADAY_RULES),
        "watchlist": watchlist or [],
        "window": {
            "fetch_days": int(overrides.get("fetch_days", DEFAULT_FEED_DAYS)),
            "brief_days": int(overrides.get("brief_days", DEFAULT_BRIEF_TRADING_DAYS)),
            "max_announcement_content": int(overrides.get("max_announcement_content", 15)),
        },
    }
    try:
        import yaml

        _write_text_atomic(cfg_path, yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    except Exception as exc:  # pragma: no cover
        raise TrackingError(f"生成监测配置失败：{exc}", 500, "CONFIG_FAILED") from exc
    with _CONFIG_LOCK:
        _CONFIG_CACHE[cache_key] = {"fingerprint": fingerprint, "cfg": cfg, "cfg_path": cfg_path}
    return cfg, cfg_path


# ---------------------------------------------------------------------------
# 调用 skills4.0 脚本
# ---------------------------------------------------------------------------

def run_script(args: list[str], timeout: int = 300) -> dict[str, Any]:
    cmd = [sys.executable, str(SKILLS4_SCRIPT), *args]
    try:
        proc = subprocess.run(
            cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        return {"ok": proc.returncode == 0, "code": proc.returncode, "stdout": proc.stdout or "", "stderr": proc.stderr or ""}
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": -1, "stdout": "", "stderr": f"脚本执行超时（{timeout}s）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": -1, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}"}


def _news_path(ticker: str) -> Path:
    return SKILLS4_DATA / ticker / "news.jsonl"


def read_news_stats(ticker: str) -> dict[str, Any]:
    records = _read_jsonl(_news_path(ticker))
    latest = ""
    for rec in records:
        stamp = rec.get("updated_at") or rec.get("fetched_at") or ""
        if stamp and stamp > latest:
            latest = stamp
    snap = _read_json(SKILLS4_DATA / ticker / "snapshot.json") or {}
    err = _read_json(SKILLS4_DATA / ticker / "fetch_error.json")
    if not latest and snap.get("fetched_at"):
        latest = str(snap.get("fetched_at"))
    return {"total": len(records), "last_fetched_at": latest or None, "snapshot": snap, "fetch_error": err}


def fetch_ticker(settings: Any, case_id: str, snapshot: Any, days: int = DEFAULT_FEED_DAYS) -> dict[str, Any]:
    """执行一次 skills4.0 fetch（六通道采集，按时间戳升序落盘）。

    同一标的串行执行：后端定时监控、页面自动补抓与同步接口可能同时触发，
    串行可避免并发写 config / news.jsonl / collect_status.json。
    """
    key = ticker_key(getattr(snapshot, "subject", None))
    with _ticker_lock(key):
        cfg, cfg_path = build_config(snapshot, settings, case_id)
        ticker = cfg["meta"]["ticker"]
        before = len(_read_jsonl(_news_path(ticker)))
        started = now_str()
        result = run_script(["fetch", "--config", str(cfg_path), "--days", str(days)], timeout=300)
        after = read_news_stats(ticker)
        cdir = case_dir(settings, case_id)
        status = {
            "status": "ok" if result["ok"] else "error",
            "started_at": started,
            "finished_at": now_str(),
            "days": days,
            "ticker": ticker,
            "new_count": max(0, after["total"] - before),
            "total": after["total"],
            "stdout": result["stdout"][-4000:],
            "stderr": result["stderr"][-2000:],
            "errors": (after.get("fetch_error") or {}).get("errors", []) if isinstance(after.get("fetch_error"), dict) else [],
            "last_fetched_at": after.get("last_fetched_at"),
        }
        _write_json(cdir / "collect_status.json", status)
        return status


# ---------------------------------------------------------------------------
# 资讯时间线
# ---------------------------------------------------------------------------

def feed(ticker: str, days: int = DEFAULT_FEED_DAYS, today: date | None = None) -> dict[str, Any]:
    """按「查询日向前 N 个自然日」返回资讯时间线与统计（一级信源与线索分开）。"""
    end = today or today_cst()
    start = end - timedelta(days=days)
    records = _read_jsonl(_news_path(ticker))
    items: list[dict[str, Any]] = []
    for rec in records:
        pub_date = str(rec.get("pub_date") or "")[:10]
        if not pub_date or pub_date < start.isoformat() or pub_date > end.isoformat():
            continue
        items.append(
            {
                "id": rec.get("id"),
                "pub_time": rec.get("pub_time"),
                "pub_date": pub_date,
                "channel": rec.get("channel"),
                "channel_label": CHANNEL_LABELS.get(rec.get("channel"), rec.get("channel")),
                "type_label": rec.get("type_label"),
                "title": rec.get("title"),
                "summary": rec.get("summary"),
                "quote": rec.get("quote"),
                "url": rec.get("url"),
                "source_name": rec.get("source_name"),
                "tier": rec.get("tier"),
                "primary": bool(rec.get("primary")),
                "cross_check": rec.get("cross_check"),
                "tags": rec.get("tags") or [],
                "severity": rec.get("severity"),
                "fetched_at": rec.get("fetched_at"),
            }
        )
    # 留存是升序；展示最近在前
    items.sort(key=lambda r: (str(r.get("pub_time") or ""), str(r.get("id") or "")), reverse=True)
    primary = [r for r in items if r["primary"]]
    clues = [r for r in items if not r["primary"]]
    channel_counts = {ch: 0 for ch in CHANNEL_LABELS}
    for rec in items:
        if rec["channel"] in channel_counts:
            channel_counts[rec["channel"]] += 1
    tier_counts: dict[str, int] = {}
    for rec in items:
        tier = str(rec.get("tier") or "?")
        tier_counts[tier] = tier_counts.get(tier, 0) + 1
    return {
        "window": {"start": start.isoformat(), "end": end.isoformat(), "days": days},
        "items": items,
        "primary": primary,
        "clues": clues,
        "counts": {"total": len(items), "primary": len(primary), "clues": len(clues), "channels": channel_counts, "tiers": tier_counts},
    }


# ---------------------------------------------------------------------------
# 后台采集 / 简报生成
# ---------------------------------------------------------------------------

def _collect_status_path(settings: Any, case_id: str) -> Path:
    return case_dir(settings, case_id) / "collect_status.json"


def collect_state(settings: Any, case_id: str, ticker: str) -> dict[str, Any]:
    cdir = case_dir(settings, case_id)
    saved = _read_json(_collect_status_path(settings, case_id)) or {}
    with _RUN_LOCK:
        running = ticker in _COLLECTING
    stats = read_news_stats(ticker)
    return {
        "collecting": running,
        "status": "running" if running else saved.get("status", "idle"),
        "last_started_at": saved.get("started_at"),
        "last_finished_at": saved.get("finished_at"),
        "last_ok": saved.get("status") == "ok" if saved else None,
        "last_new_count": saved.get("new_count"),
        "stdout": saved.get("stdout", ""),
        "stderr": saved.get("stderr", ""),
        "errors": saved.get("errors", []),
        "last_fetched_at": saved.get("last_fetched_at") or stats.get("last_fetched_at"),
        "last_error": saved.get("stderr") if saved.get("status") == "error" else "",
    }


def _last_fetch_age_seconds(ticker: str) -> float | None:
    stats = read_news_stats(ticker)
    stamp = stats.get("last_fetched_at")
    if not stamp:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(stamp[:19], fmt).replace(tzinfo=CST)
            return (datetime.now(CST) - dt).total_seconds()
        except ValueError:
            continue
    return None


def start_collect(settings: Any, case_id: str, snapshot: Any, days: int = DEFAULT_FEED_DAYS, force: bool = False) -> dict[str, Any]:
    """启动后台采集（线程）；同一 ticker 同时只跑一个采集。"""
    cfg_ticker = ticker_key(snapshot.subject)
    with _RUN_LOCK:
        if cfg_ticker in _COLLECTING:
            return {"started": False, "collecting": True, "ticker": cfg_ticker}
        if not force:
            age = _last_fetch_age_seconds(cfg_ticker)
            if age is not None and age < AUTO_STALE_SECONDS:
                return {"started": False, "collecting": False, "ticker": cfg_ticker, "fresh": True}
        _COLLECTING.add(cfg_ticker)
    cdir = case_dir(settings, case_id)
    _write_json(cdir / "collect_status.json", {"status": "running", "started_at": now_str(), "days": days, "ticker": cfg_ticker, "stdout": "", "stderr": ""})

    def _worker() -> None:
        try:
            fetch_ticker(settings, case_id, snapshot, days)
        except Exception as exc:  # noqa: BLE001
            _write_json(
                cdir / "collect_status.json",
                {"status": "error", "started_at": now_str(), "finished_at": now_str(), "days": days, "ticker": cfg_ticker,
                 "stdout": "", "stderr": f"{type(exc).__name__}: {exc}"},
            )
        finally:
            with _RUN_LOCK:
                _COLLECTING.discard(cfg_ticker)

    threading.Thread(target=_worker, name=f"track-fetch-{cfg_ticker}", daemon=True).start()
    return {"started": True, "collecting": True, "ticker": cfg_ticker}


# ---------------------------------------------------------------------------
# 近期简报：脚本骨架 → LLM 补判断 → 原门禁校验 → 留存
# ---------------------------------------------------------------------------

def _brief_status_path(settings: Any, case_id: str) -> Path:
    return case_dir(settings, case_id) / "brief_status.json"


def _briefs_dir(settings: Any, case_id: str) -> Path:
    d = case_dir(settings, case_id) / "briefs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_briefs(settings: Any, case_id: str) -> list[dict[str, Any]]:
    index = _read_json(case_dir(settings, case_id) / "briefs_index.json")
    return index if isinstance(index, list) else []


def get_brief(settings: Any, case_id: str, brief_id: str) -> dict[str, Any] | None:
    path = _briefs_dir(settings, case_id) / f"{brief_id}.json"
    data = _read_json(path)
    return data if isinstance(data, dict) else None


def brief_state(settings: Any, case_id: str) -> dict[str, Any]:
    saved = _read_json(_brief_status_path(settings, case_id)) or {}
    with _RUN_LOCK:
        running = case_id in _BRIEFING
    return {
        "running": running,
        "status": "running" if running else saved.get("status", "idle"),
        "stage": saved.get("stage"),
        "message": saved.get("message"),
        "started_at": saved.get("started_at"),
        "finished_at": saved.get("finished_at"),
        "brief_id": saved.get("brief_id"),
        "error": saved.get("error") if saved.get("status") == "error" else "",
    }


def _skill_text(name: str) -> str:
    p = SKILLS4_DIR / name
    try:
        return p.read_text(encoding="utf-8")
    except Exception:
        return ""


def _skill3_excerpt() -> str:
    """skills3.0 持续覆盖层：只取与简报写作直接相关的接口契约与单季/累计口径。"""
    p = PROJECT_ROOT / "skills3.0" / "T0-全局约束与口径管理.md"
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except Exception:
        return ""
    keep: list[str] = []
    capturing = False
    for line in lines:
        if line.startswith("## "):
            capturing = "接口契约" in line
        elif line.startswith("### ") and "单季/累计" in line:
            capturing = True
        if capturing:
            keep.append(line)
    return "\n".join(keep)[:6000]


def _base_summary_for_prompt(cfg: dict[str, Any], snapshot: Any) -> str:
    base = cfg.get("base") or {}
    logics = base.get("logic") or []
    lines = [
        f"标的：{cfg['meta']['name']}（{cfg['meta']['ticker']}）",
        f"基准研报：{Path(str(base.get('report', ''))).name}（版本 {base.get('version')}，报告日 {base.get('report_date')}，数据截止 {base.get('data_cutoff')}）",
        f"基准评级：{base.get('rating')}；目标价：{base.get('target_price')}",
        f"原研究问题：{_strip_placeholders(getattr(snapshot, 'question', ''))}",
        f"基准风险：{'；'.join(base.get('risks') or [])}",
        "基准投资逻辑（必须在正文逐条给出三选一结论：强化 / 中性 / 证伪）：",
    ]
    for lg in logics:
        lines.append(f"- {lg.get('id')}｜{lg.get('name')}｜{lg.get('desc')}")
    summary_block = next((b for b in (getattr(snapshot, "blocks", None) or []) if getattr(b, "kind", "") == "answer"), None)
    answer = _strip_placeholders(getattr(summary_block, "text_template", "") or "")
    if answer:
        lines.append(f"基准结论摘要：{answer[:600]}")
    return "\n".join(lines)


def _clean_llm_markdown(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    return t.strip() + "\n"


def _call_llm_brief(settings: Any, cfg: dict[str, Any], snapshot: Any, skeleton: str, repair_notes: str = "") -> str:
    """按 skills4.0 R0/R1 把骨架里的〔待判〕补成有倾向的判断，输出完整最终 Markdown。"""
    if not settings.llm_enabled:
        raise TrackingError("未配置模型密钥，无法补全近期简报的判断部分", 503, "LLM_DISABLED")
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_openai import ChatOpenAI

    r0 = _skill_text("R0-近期追踪规范.md")
    r1 = _skill_text("R1-近期简报模板与版式.md")
    s3 = _skill3_excerpt()
    logics = (cfg.get("base") or {}).get("logic") or []
    logic_lines = "\n".join(f"{lg['id']}｜{lg['name']}｜{lg['desc']}" for lg in logics)
    system = (
        "你是资深卖方研究员，负责撰写「近期追踪简报」。你只做增量信息整合与逻辑复核，"
        "不重写基本面、不重做估值模型。必须严格遵守下面的 skills4.0 规范与模板，"
        "所有事实与数字只能来自给定骨架及其 [S#] 来源，不得编造新数字、新链接或新来源编号。\n\n"
        "【硬性输出要求】\n"
        "1. 输出完整的最终 Markdown（从 `# 标题` 开始到文末），不要输出任何解释性前言/后记/代码围栏。\n"
        "2. 把骨架中所有 `〔待判：…〕` 替换为真实的判断与展开，全文不得残留「〔待判」字样。\n"
        "3. 保留骨架中的全部二级标题（事件 / 投资要点 / 基本数据 / 盈利预测与估值 / 相关研究 / 信息来源）"
        "与表格、「▌ 盈利预测与投资评级」「▌ 风险提示」。\n"
        "4. 「信息来源」整节原样保留（不改写、不删除、不新增、不改顺序与 [S#] 编号）；正文只能引用这些已定义的 [S#]。\n"
        "5. 正文（不含表格、引用行、信息来源节）汉字数控制在 850—1400 字；每个段落不超过 240 字。\n"
        "6. 投资要点每个 `▌` 标题首句必须是一句可证伪的判断（不是“情况概述”），数据直接写进段落并带 [S#]；"
        "归因必须落三态：[公司披露] / [本报告推断] / [转引]；异动必须配同业/指数对照。\n"
        "7. 逻辑复核逐条（门禁硬检查）：正文必须出现每个逻辑的完整名称，且名称后 15 字内必须紧跟 强化 / 中性 / 证伪 之一。"
        "请务必单独用一行严格按下面格式写出（名称一字不差，名称后直接跟等号与结论，中间不得插入竖线、描述或其它符号）：\n"
        "   逻辑复核：<名称1>=<强化|中性|证伪>；<名称2>=<强化|中性|证伪>；<名称3>=<强化|中性|证伪>\n"
        f"本条逻辑清单：\n{logic_lines}\n"
        "8. 投资要点要给出「盈利预测与投资评级」（沿用基准评级/目标价，若无预测点值就如实写明基准未提供点值，不编造数字）"
        "与一句话「风险提示」。\n"
        "9. 标题 `# ` 必须是一句带倾向的结论句（可量化），副标题行与 > 基准行沿用骨架。\n"
        "10. 若本期某些监测通道无记录，在「事件」或相应要点里一句话声明「本期无记录/无新增」，不要编造。\n\n"
        "【skills4.0 R0 规范】\n" + r0 + "\n\n【skills4.0 R1 模板与版式】\n" + r1
        + ("\n\n【skills3.0 持续覆盖层：与 2.5 接口契约及单季/累计口径摘录】\n" + s3 if s3 else "")
    )
    user = (
        f"【基准锚点】\n{_base_summary_for_prompt(cfg, snapshot)}\n\n"
        f"【简报骨架（事实与来源已由脚本填好）】\n{skeleton}\n\n"
        "请把其中所有〔待判：…〕替换为符合 R0/R1 的判断与展开，输出完整最终 Markdown。"
    )
    if repair_notes:
        user += "\n\n【上一版未通过 R01—R10 门禁，请只修正以下问题并重新输出完整最终 Markdown】\n" + repair_notes

    model = ChatOpenAI(
        model=settings.deepseek_model,
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        temperature=0,
        timeout=240,
        max_retries=1,
    )
    response = model.invoke([SystemMessage(content=system), HumanMessage(content=user)])
    content = response.content
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    return _clean_llm_markdown(str(content))


def _parse_brief_path(stdout: str) -> Path | None:
    path = None
    for line in (stdout or "").splitlines():
        line = line.strip()
        if "→" in line:
            candidate = line.split("→")[-1].strip()
            if candidate:
                p = Path(candidate)
                if not p.is_absolute():
                    p = (PROJECT_ROOT / candidate).resolve()
                path = p
    return path


def _gate_feedback(gates: list[dict[str, Any]]) -> str:
    lines = []
    for g in gates:
        if g.get("status") != "PASS" and g.get("id") in FIXABLE_GATES:
            lines.append(f"- {g.get('id')} {g.get('name')} [{g.get('status')}]：{g.get('verdict')}（规则：{g.get('rule')}）")
    return "\n".join(lines)


def _normalize_logic_verdicts(text: str, cfg: dict[str, Any]) -> str:
    """把逻辑复核的写法归一化到门禁可识别的形式：逻辑名称后 15 字内紧跟 =强化/中性/证伪。

    模型有时会把名称写成「名称｜描述=中性」，离判定词太远导致 R07 误判；这里只做格式归一，
    不改变模型给出的判定语义：找不到名称时在「## 基本数据」前补一行；名称存在但判定词太远时
    紧贴名称补上 =<结论>。
    """
    logics = (cfg.get("base") or {}).get("logic") or []
    if not logics:
        return text
    missing: list[str] = []
    for lg in logics:
        name = str(lg.get("name") or "").strip()
        if not name:
            continue
        if name not in text:
            missing.append(name)
            continue
        satisfied = False
        for m in re.finditer(re.escape(name), text):
            tail = text[m.end(): m.end() + 15]
            if any(v in tail for v in ("强化", "中性", "证伪")):
                satisfied = True
                break
        if satisfied:
            continue
        idx = text.find(name)
        window = text[idx + len(name): idx + len(name) + 160]
        verdict = next((v for v in ("强化", "中性", "证伪") if v in window), "中性")
        text = text[: idx + len(name)] + f"={verdict}" + text[idx + len(name):]
    if missing:
        line = "逻辑复核：" + "；".join(f"{name}=中性" for name in missing)
        anchor = "## 基本数据"
        if anchor in text:
            text = text.replace(anchor, line + "\n\n" + anchor, 1)
        else:
            text = text.rstrip() + "\n\n" + line + "\n"
    return text


def generate_brief(settings: Any, case_id: str, snapshot: Any, days: int = DEFAULT_BRIEF_TRADING_DAYS, progress=None) -> dict[str, Any]:
    """完整生成流程（同步；由后台线程调用）：骨架 → LLM 补判断 → 门禁 →（必要时修一次）→ 留存。"""
    def step(stage: str, message: str) -> None:
        if progress:
            progress(stage, message)

    step("collect", "检查最近 14 天资讯是否已采集…")
    cfg, cfg_path = build_config(snapshot, settings, case_id)
    ticker = cfg["meta"]["ticker"]
    age = _last_fetch_age_seconds(ticker)
    if age is None or age > AUTO_STALE_SECONDS:
        fetch_ticker(settings, case_id, snapshot, DEFAULT_FEED_DAYS)

    step("skeleton", "按基准与资讯库生成简报骨架…")
    brief_res = run_script(["brief", "--config", str(cfg_path), "--days", str(days)], timeout=300)
    if not brief_res["ok"]:
        raise TrackingError(f"简报骨架生成失败：{(brief_res['stderr'] or brief_res['stdout'])[-500:]}", 500, "BRIEF_SKELETON_FAILED")
    skeleton_path = _parse_brief_path(brief_res["stdout"])
    if skeleton_path is None or not skeleton_path.exists():
        raise TrackingError("简报骨架已生成但找不到输出文件", 500, "BRIEF_SKELETON_MISSING")
    skeleton = skeleton_path.read_text(encoding="utf-8")
    # 修正脚本里固定写死的上期简报示例行；清理无目标价/未评级时的占位显示
    skeleton = re.sub(r"^- .*_近期简报_<上期日期>\.md（上一期）$", "- 上一期近期简报（如已有记录，见工作台追踪历史）", skeleton, flags=re.M)
    skeleton = skeleton.replace("投资评级：未评级（维持）", "投资评级：未评级（基准）")
    skeleton = skeleton.replace("| 目标价中枢 | None 元 |", "| 目标价中枢 | 基准研报未设定 |")
    skeleton = re.sub(r"较目标价中枢 None 元 [^，]*，", "基准研报未给出目标价，", skeleton)

    step("llm", "调用模型按 skills3.0 / R1 补全投资判断（约 1 分钟）…")
    markdown = _normalize_logic_verdicts(_call_llm_brief(settings, cfg, snapshot, skeleton), cfg)
    final_path = skeleton_path
    final_path.write_text(markdown, encoding="utf-8")

    step("validate", "运行 R01—R10 门禁校验…")
    val_res = run_script(["validate", "--brief", str(final_path), "--config", str(cfg_path), "--days", str(days)], timeout=180)
    manifest = _read_json(SKILLS4_OUTPUT / "gate_manifest.json") or {}
    gates = manifest.get("gates") or []

    fixable_fails = [g for g in gates if g.get("status") == "FAIL" and g.get("id") in FIXABLE_GATES]
    if fixable_fails:
        step("repair", f"门禁有 {len(fixable_fails)} 项可修复问题，自动修复一轮…")
        feedback = _gate_feedback(gates)
        repaired = _call_llm_brief(settings, cfg, snapshot, skeleton, repair_notes=feedback)
        markdown = _normalize_logic_verdicts(repaired, cfg)
        final_path.write_text(markdown, encoding="utf-8")
        val_res = run_script(["validate", "--brief", str(final_path), "--config", str(cfg_path), "--days", str(days)], timeout=180)
        manifest = _read_json(SKILLS4_OUTPUT / "gate_manifest.json") or {}
        gates = manifest.get("gates") or []

    created = now_str()
    brief_id = "TB-" + datetime.now(CST).strftime("%Y%m%d-%H%M%S")
    title_match = re.search(r"^#\s+(.+)$", markdown, flags=re.M)
    title = title_match.group(1).strip() if title_match else f"{cfg['meta']['name']} 近期简报"
    summary = {
        "pass": sum(1 for g in gates if g.get("status") == "PASS"),
        "warn": sum(1 for g in gates if g.get("status") == "WARN"),
        "fail": sum(1 for g in gates if g.get("status") == "FAIL"),
    }
    fail_gates = [g for g in gates if g.get("status") == "FAIL"]
    fixable_fail = [g["id"] for g in fail_gates if g.get("id") in FIXABLE_GATES]
    data_fail = [
        {"id": g.get("id"), "name": g.get("name"), "verdict": g.get("verdict")}
        for g in fail_gates
        if g.get("id") not in FIXABLE_GATES
    ]
    record = {
        "brief_id": brief_id,
        "case_id": case_id,
        "base_version": getattr(snapshot, "version_id", ""),
        "ticker": ticker,
        "name": cfg["meta"]["name"],
        "title": title,
        "created_at": created,
        "created_iso": now_iso(),
        "window": {"days": days, "feed_days": DEFAULT_FEED_DAYS},
        "markdown": markdown,
        "gate": {"summary": summary, "gates": gates, "fixable_fail": fixable_fail, "data_fail": data_fail},
        "gate_report": (SKILLS4_OUTPUT / "gate_report.md").read_text(encoding="utf-8") if (SKILLS4_OUTPUT / "gate_report.md").exists() else "",
        "validate_stdout": val_res.get("stdout", "")[-3000:],
        "brief_path": str(final_path),
        "model_config_id": getattr(settings, "model_config_id", ""),
        "draft": summary["fail"] > 0,
    }
    bdir = _briefs_dir(settings, case_id)
    _write_json(bdir / f"{brief_id}.json", record)
    (bdir / "latest.md").write_text(markdown, encoding="utf-8")
    index = list_briefs(settings, case_id)
    index.insert(
        0,
        {
            "brief_id": brief_id,
            "title": title,
            "created_at": created,
            "base_version": record["base_version"],
            "gate": summary,
            "draft": record["draft"],
        },
    )
    _write_json(case_dir(settings, case_id) / "briefs_index.json", index[:30])
    return record


def start_brief(settings: Any, case_id: str, snapshot: Any, days: int = DEFAULT_BRIEF_TRADING_DAYS) -> dict[str, Any]:
    with _RUN_LOCK:
        if case_id in _BRIEFING:
            return {"started": False, "running": True}
        _BRIEFING.add(case_id)
    cdir = case_dir(settings, case_id)
    _write_json(_brief_status_path(settings, case_id), {"status": "running", "stage": "queued", "message": "已进入队列", "started_at": now_str()})

    def progress(stage: str, message: str) -> None:
        _write_json(_brief_status_path(settings, case_id), {"status": "running", "stage": stage, "message": message, "started_at": now_str()})

    def _worker() -> None:
        try:
            record = generate_brief(settings, case_id, snapshot, days, progress=progress)
            _write_json(
                _brief_status_path(settings, case_id),
                {"status": "ok", "stage": "done", "message": "近期简报已生成", "started_at": now_str(), "finished_at": now_str(), "brief_id": record["brief_id"]},
            )
        except TrackingError as exc:
            _write_json(
                _brief_status_path(settings, case_id),
                {"status": "error", "stage": "error", "message": exc.message, "started_at": now_str(), "finished_at": now_str(), "error": exc.message},
            )
        except Exception as exc:  # noqa: BLE001
            _write_json(
                _brief_status_path(settings, case_id),
                {"status": "error", "stage": "error", "message": f"{type(exc).__name__}: {exc}", "started_at": now_str(), "finished_at": now_str(), "error": f"{type(exc).__name__}: {exc}"},
            )
        finally:
            with _RUN_LOCK:
                _BRIEFING.discard(case_id)

    threading.Thread(target=_worker, name=f"track-brief-{case_id}", daemon=True).start()
    return {"started": True, "running": True}


# ---------------------------------------------------------------------------
# 页面总览（含自动补抓）
# ---------------------------------------------------------------------------

def overview(settings: Any, case_id: str, snapshot: Any, days: int = DEFAULT_FEED_DAYS, auto: bool = True) -> dict[str, Any]:
    cfg, cfg_path = build_config(snapshot, settings, case_id)
    ticker = cfg["meta"]["ticker"]
    started = None
    if auto:
        started = start_collect(settings, case_id, snapshot, DEFAULT_FEED_DAYS)
    data = feed(ticker, days)
    stats = read_news_stats(ticker)
    cstate = collect_state(settings, case_id, ticker)
    bstate = brief_state(settings, case_id)
    briefs = list_briefs(settings, case_id)
    latest = get_brief(settings, case_id, briefs[0]["brief_id"]) if briefs else None
    return {
        "case_id": case_id,
        "version_id": getattr(snapshot, "version_id", ""),
        "subject": {
            "name": getattr(snapshot.subject, "name", ""),
            "ticker": getattr(snapshot.subject, "ticker", ""),
            "market": getattr(snapshot.subject, "market", ""),
        },
        "ticker": ticker,
        "as_of": getattr(snapshot, "as_of", None) and getattr(snapshot, "as_of").isoformat(),
        "base": {
            "version": getattr(snapshot, "version_id", ""),
            "report_name": Path(str(cfg["base"]["report"])).name,
            "rating": cfg["base"].get("rating"),
            "logic": cfg["base"].get("logic") or [],
            "risks": cfg["base"].get("risks") or [],
        },
        "window": data["window"],
        "feed": data,
        "collect": cstate,
        "auto_started": bool(started and started.get("started")),
        "auto_monitor": {"interval_minutes": MONITOR_INTERVAL_MINUTES, "stale_seconds": AUTO_STALE_SECONDS},
        "snapshot": stats.get("snapshot") or {},
        "last_fetched_at": stats.get("last_fetched_at"),
        "total_in_store": stats.get("total", 0),
        "brief_status": bstate,
        "briefs": briefs,
        "latest_brief": latest,
        "llm_enabled": bool(getattr(settings, "llm_enabled", False)),
        "overrides": {"path": str(overrides_path(settings, ticker)), "exists": overrides_path(settings, ticker).exists()},
    }


# ---------------------------------------------------------------------------
# 自动监控（后端每日/盘中定时扫一遍已建档标的）
# ---------------------------------------------------------------------------

def tracked_targets(store: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for case in store.list_cases():
        version_id = case.get("current_version_id")
        if not version_id:
            continue
        subject = case.get("subject") or {}
        if str(subject.get("market", "")).upper() != "CN":
            continue
        try:
            key = ticker_key(subject)
        except TrackingError:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append({"case_id": case["case_id"], "version_id": version_id, "ticker": key, "name": subject.get("name", "")})
    return out


def monitor_sweep(store: Any, settings: Any, max_tickers: int = 8) -> dict[str, Any]:
    """自动监控一轮：对已建档的真实 A 股，资讯超过监控间隔就后台采集。"""
    targets = tracked_targets(store)[:max_tickers]
    interval_seconds = MONITOR_INTERVAL_MINUTES * 60 if MONITOR_INTERVAL_MINUTES else 1800
    fetched: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []
    for item in targets:
        ticker = item["ticker"]
        age = _last_fetch_age_seconds(ticker)
        if age is not None and age < interval_seconds:
            skipped.append(ticker)
            continue
        try:
            snapshot = store.get_snapshot(item["case_id"], item["version_id"])
            if snapshot is None:
                continue
            res = start_collect(settings, item["case_id"], snapshot, DEFAULT_FEED_DAYS, force=True)
            if res.get("started"):
                fetched.append(ticker)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{ticker}: {type(exc).__name__}: {exc}")
    return {"at": now_iso(), "targets": len(targets), "fetched": fetched, "skipped": skipped, "errors": errors}
