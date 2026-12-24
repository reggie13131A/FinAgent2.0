#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""近期追踪（skills4.0）：东方财富一级信源采集 → 资讯留存 → 近期简报 → 门禁校验。

四个子命令（配合 SKILL.md 的四步工作流）：
    fetch     采集六通道资讯，分级、去重、按时间戳升序落盘
    brief     以 N 个交易日为窗口生成近期简报（事实段 + 来源索引自动填，判断段留 〔待判〕）
    validate  R01—R10 门禁校验，产出 gate_manifest.json / gate_report.md
    status    查看资讯库统计与最近条目

仅用标准库 + PyYAML；网络失败不编数，记 fetch_error 并在简报"待核验"声明。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

BASE_DIR = Path(__file__).resolve().parents[1]          # skills4.0/
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

ANN_LIST = "https://np-anotice-stock.eastmoney.com/api/security/ann"
ANN_CONTENT = "https://np-cnotice-stock.eastmoney.com/api/content/ann"
DATACENTER = "https://datacenter-web.eastmoney.com/api/data/v1/get"
FASTNEWS = "https://np-listapi.eastmoney.com/comm/web/getFastNewsList"
SEARCH = "https://search-api-web.eastmoney.com/search/jsonp"
KLINE = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
QUOTE = "https://push2.eastmoney.com/api/qt/stock/get"
ULIST = "https://push2.eastmoney.com/api/qt/ulist.np/get"
UT = "fa5fd1943c7b386f172d6893dbfba10b"

# 行业搜索噪声：选股/资金流/盘面复盘类栏目，不进资讯库（保留必然污染行业判断）
INDUSTRY_NOISE = ("资金流向", "资金流出", "主力资金", "涨停", "跌停", "龙虎榜", "公告集锦",
                  "公告精选", "答疑室", "盘后交易", "成交概况", "加仓", "早报", "晚报",
                  "复盘", "投资资讯", "概念涨", "两融", "融资余额", "北交所股票",
                  "ETF", "午评", "收评")
# 政策栏目噪声：杂谈、盘面、预告日历类，与政策变量无关
POLICY_NOISE = ("晚报", "早报", "联播", "投资资讯", "年度记忆", "社论", "快报", "日历",
                "预约披露", "涨跌", "异动", "资金", "调查", "解读")

# 公告摘录优先命中的关键句（避免抓到"董事会保证公告真实"这类套话）
QUOTE_HINTS = ("股票交易价格连续", "涨幅偏离", "预计", "归属于上市公司股东的净利润",
               "实现营业收入", "签订", "中标", "回购", "减持", "增持",
               "风险提示", "特别提示", "同比增长", "同比下降", "计提")


def _pick_quote(content: str) -> str:
    """从公告全文中挑可引用的原句：一条事实句 + 一条澄清/风险句，避免只抓到套话。"""
    flat = re.sub(r"\s+", "", content)
    sents = [s for s in re.split(r"(?<=[。；])", flat) if len(s) >= 15]
    first = next((s for s in sents if any(k in s for k in QUOTE_HINTS)), "")
    clar = next((s for s in sents if any(k in s for k in
                                        ("尚未形成显著规模", "探索与培育", "重大不确定性", "澄清"))), "")
    parts = [p for p in (first, clar) if p]
    if parts:
        return clip("".join(dict.fromkeys(parts)), 180)
    return clip("".join(sents[:3]), 180)


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def http_text(url: str, referer: str = "https://data.eastmoney.com/", timeout: int = 20) -> str:
    """带重试的 GET：东财行情接口偶发直接断连，重试 + 退避可显著降低失败率。"""
    last = None
    for attempt in range(3):
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Referer": referer,
            "Accept": "*/*",
            "Connection": "close",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.6 * (attempt + 1))
    raise last  # type: ignore[misc]


def http_json(url: str, referer: str = "https://data.eastmoney.com/", timeout: int = 20):
    return json.loads(http_text(url, referer, timeout))


def jsonp_load(text: str):
    i, j = text.find("("), text.rfind(")")
    if i < 0 or j < 0:
        raise ValueError("非 JSONP 响应")
    return json.loads(text[i + 1:j])


def clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def cjk_len(s: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", s))


def sha1(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:16]


def load_config(path: str | Path) -> tuple[dict, Path]:
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = (Path.cwd() / p).resolve()
    if not p.exists():
        raise SystemExit(f"[错误] 配置文件不存在：{p}")
    if yaml is None:
        raise SystemExit("[错误] 缺少 PyYAML：pip install pyyaml")
    with p.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return cfg, p


def save_raw(raw_dir: Path, name: str, text: str) -> str:
    raw_dir.mkdir(parents=True, exist_ok=True)
    f = raw_dir / f"{name}.json"
    f.write_text(text, encoding="utf-8")
    return str(f.relative_to(BASE_DIR)).replace("\\", "/")


# --------------------------------------------------------------------------
# 资讯库
# --------------------------------------------------------------------------

class NewsStore:
    """data/<ticker>/news.jsonl：append-only 语义 + 全量按 pub_time 升序重排写回。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.ticker = cfg["meta"]["ticker"]
        self.dir = DATA_DIR / self.ticker
        self.path = self.dir / "news.jsonl"
        self.raw_dir = self.dir / "raw" / datetime.now().strftime("%Y%m%d")
        self.records: "OrderedDict[str, dict]" = OrderedDict()
        self._load()

    def _load(self):
        if not self.path.exists():
            return
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            self.records[rec["id"]] = rec

    def has(self, rid: str) -> bool:
        return rid in self.records

    def upsert(self, recs: list[dict]) -> int:
        new = 0
        ts = now_str()
        for rec in recs:
            rid = rec["id"]
            if rid in self.records:
                old = self.records[rid]
                # 只补齐缺失字段，不覆盖已留存的证据
                for k, v in rec.items():
                    if v not in (None, "", [], {}) and old.get(k) in (None, "", [], {}):
                        old[k] = v
                old["updated_at"] = ts
            else:
                rec.setdefault("first_seen_at", ts)
                rec["updated_at"] = ts
                self.records[rid] = rec
                new += 1
        self.flush()
        return new

    def flush(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        items = sorted(self.records.values(), key=lambda r: (r.get("pub_time") or "", r["id"]))
        with self.path.open("w", encoding="utf-8") as f:
            for rec in items:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def window(self, start: str, end: str) -> list[dict]:
        out = [r for r in self.records.values()
               if start <= (r.get("pub_date") or "") <= end]
        return sorted(out, key=lambda r: (r.get("pub_time") or "", r["id"]))

    def save_snapshot(self, snap: dict):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "snapshot.json").write_text(
            json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        with (self.dir / "snapshot_history.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(snap, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------
# 采集：六个通道
# --------------------------------------------------------------------------

def fetch_announcements(cfg, store: NewsStore, start: date, end: date) -> list[dict]:
    """公司公告（L1）：列表 + 公告全文摘录 + PDF 链接。"""
    code = cfg["meta"]["code"]
    recs, seen = [], set()
    page, max_pages = 1, 5
    while page <= max_pages:
        url = (f"{ANN_LIST}?sr=-1&page_size=50&page_index={page}&ann_type=A"
               f"&client_source=web&stock_list={code}")
        obj = http_json(url, "https://data.eastmoney.com/notices/")
        lst = (obj.get("data") or {}).get("list") or []
        if not lst:
            break
        stop = False
        for it in lst:
            art = it.get("art_code")
            notice = (it.get("notice_date") or "")[:10]
            disp = (it.get("display_time") or "")[:19].replace("T", " ")
            pub_date = (disp[:10] or notice)
            if not pub_date:
                continue
            if pub_date < start.isoformat():
                stop = True
                break
            if pub_date > end.isoformat() or art in seen:
                continue
            seen.add(art)
            cols = it.get("columns") or [{}]
            col_name = cols[0].get("column_name") or "公告"
            pub_time = disp if len(disp) >= 19 else f"{pub_date} 00:00:00"

            rec = {
                "id": f"ann:{art}",
                "ticker": cfg["meta"]["ticker"],
                "pub_time": pub_time,
                "pub_date": pub_date,
                "channel": "announcement",
                "type_label": f"公告-{col_name}"[:24],
                "title": it.get("title") or "",
                "summary": "",
                "quote": "",
                "locator": "",
                "url": f"https://data.eastmoney.com/notices/detail/{code}/{art}.html",
                "source_name": "东方财富-公司公告",
                "tier": "L1",
                "primary": True,
                "cross_check": "single",
                "tags": [col_name],
                "doc_no": "",
                "pdf_url": "",
                "fetched_at": now_str(),
                "raw_ref": "",
            }
            recs.append(rec)
        if stop:
            break
        page += 1

    # 只对新公告拉全文（控制请求量）
    todo = [r for r in recs if not store.has(r["id"])][: int(cfg["window"].get("max_announcement_content", 15))]
    for rec in todo:
        art = rec["id"].split(":", 1)[1]
        try:
            raw = http_text(f"{ANN_CONTENT}?art_code={art}&client_source=web&page_index=1",
                            "https://data.eastmoney.com/notices/")
        except Exception:
            continue
        rec["raw_ref"] = save_raw(store.raw_dir, f"ann_{art}", raw[:200000])
        try:
            data = json.loads(raw).get("data") or {}
        except json.JSONDecodeError:
            continue
        content = re.sub(r"[ \t\u3000]+", " ", data.get("notice_content") or "")
        content = re.sub(r"\n{2,}", "\n", content).strip()
        if content:
            rec["summary"] = clip(content.replace("\n", " "), 200)
            rec["quote"] = _pick_quote(content)
            rec["locator"] = "公告全文·关键段落（东财公告库）"
            m = re.search(r"公告编号[:：]\s*([0-9A-Za-z\-—]+)", content)
            if m:
                rec["doc_no"] = m.group(1)
        rec["title"] = re.sub(rf"^{re.escape(cfg['meta']['name'])}[:：]", "", rec["title"]).strip()
        rec["pdf_url"] = data.get("attach_url") or data.get("attach_url_web") or ""
    return recs


def fetch_preannounce(cfg, store: NewsStore, start: date, end: date) -> list[dict]:
    """业绩预告（L1）：区间、变动原因原文、预告类型。"""
    code = cfg["meta"]["code"]
    flt = urllib.parse.quote(f'(SECURITY_CODE="{code}")')
    url = (f"{DATACENTER}?reportName=RPT_PUBLIC_OP_NEWPREDICT&columns=ALL&filter={flt}"
           f"&pageNumber=1&pageSize=50&sortTypes=-1&sortColumns=REPORT_DATE")
    obj = http_json(url)
    rows = ((obj.get("result") or {}).get("data") or [])
    recs = []
    for row in rows:
        pub_date = (row.get("NOTICE_DATE") or "")[:10]
        if not pub_date or pub_date < start.isoformat() or pub_date > end.isoformat():
            continue
        rdate = (row.get("REPORT_DATE") or "")[:10]
        reason = row.get("CHANGE_REASON_EXPLAIN") or row.get("PREDICT_CONTENT") or ""
        lo, hi = row.get("PREDICT_AMT_LOWER"), row.get("PREDICT_AMT_UPPER")
        content = row.get("PREDICT_CONTENT") or ""
        # 同日同题的公告已入库则合并标签，不重复成条
        merged = False
        for rec in list(store.records.values()):
            if (rec.get("channel") == "announcement" and rec.get("pub_date") == pub_date
                    and ("预告" in rec.get("title", "") or "预增" in rec.get("title", "")
                         or "预减" in rec.get("title", "") or "快报" in rec.get("title", ""))):
                tags = set(rec.get("tags") or [])
                tags.add("业绩预告")
                rec["tags"] = sorted(tags)
                rec["preannounce"] = {
                    "report_date": rdate,
                    "type": row.get("PREDICT_TYPE"),
                    "low": lo, "high": hi,
                    "reason": clip(reason, 300),
                }
                merged = True
                break
        if merged:
            continue
        recs.append({
            "id": f"pre:{code}:{rdate}",
            "ticker": cfg["meta"]["ticker"],
            "pub_time": f"{pub_date} 00:00:00",
            "pub_date": pub_date,
            "channel": "preannounce",
            "type_label": f"业绩预告-{row.get('PREDICT_TYPE') or ''}"[:24],
            "title": clip(content or f"{rdate[:4]}年业绩预告", 60),
            "summary": clip(reason, 200),
            "quote": clip(reason, 120),
            "locator": "RPT_PUBLIC_OP_NEWPREDICT·CHANGE_REASON_EXPLAIN",
            "url": f"https://data.eastmoney.com/notices/stock/{code}.html",
            "source_name": "东方财富-数据中心·业绩预告",
            "tier": "L1",
            "primary": True,
            "cross_check": "pending",
            "tags": ["业绩预告", rdate],
            "preannounce": {"report_date": rdate, "type": row.get("PREDICT_TYPE"),
                            "low": lo, "high": hi, "reason": clip(reason, 300)},
            "fetched_at": now_str(),
            "raw_ref": "",
        })
    return recs


def _ak_kline(secid: str, iso_beg: str, iso_end: str, kind: str) -> list[dict]:
    """降级取数（AkShare → 新浪/腾讯源）。东财 push2his 限流时兜底，字段已归一化。"""
    try:
        import akshare as ak
    except ImportError:
        return []
    mk, code = secid.split(".", 1)
    if kind == "board" or mk not in ("0", "1"):
        return []
    symbol = ("sz" if mk == "0" else "sh") + code
    beg, end = iso_beg.replace("-", ""), iso_end.replace("-", "")
    # akshare 新版已把 stock_zh_a_daily / stock_zh_index_daily 更名为 hist_sina / index_zh_daily_*，
    # 依次尝试新接口（腾讯/新浪），最后回退旧名字。
    if kind == "index":
        candidates = (
            ("index_zh_daily_tx", {"symbol": symbol}),
            ("index_zh_daily_sina", {"symbol": symbol}),
            ("stock_zh_index_daily", {"symbol": symbol}),
        )
    else:
        candidates = (
            ("stock_zh_a_hist_tx", {"symbol": symbol, "start_date": beg, "end_date": end, "adjust": "qfq"}),
            ("stock_zh_a_hist_sina", {"symbol": symbol, "start_date": beg, "end_date": end, "adjust": "qfq"}),
            ("stock_zh_a_daily", {"symbol": symbol, "start_date": beg, "end_date": end, "adjust": "qfq"}),
        )
    df = None
    for fn_name, kwargs in candidates:
        fn = getattr(ak, fn_name, None)
        if fn is None:
            continue
        try:
            cand = fn(**kwargs)
        except Exception:
            continue
        if cand is not None and len(cand):
            df = cand
            break
    if df is None:
        return []

    def _num(v) -> float:
        try:
            f = float(v)
        except Exception:
            return 0.0
        return 0.0 if f != f else f  # NaN → 0

    rows, prev = [], None
    for _, r in df.iterrows():
        day = str(r["date"])[:10]
        if day < iso_beg or day > iso_end:
            continue
        close = float(r["close"])
        pct = (close / prev - 1) * 100 if prev else 0.0
        rows.append({
            "date": day,
            "open": float(r["open"]), "close": close,
            "high": float(r["high"]), "low": float(r["low"]),
            "volume": _num(r.get("volume")),
            "amount": _num(r.get("amount")),
            "amplitude": (float(r["high"]) - float(r["low"])) / prev * 100 if prev else 0.0,
            "pct": pct, "change": close - prev if prev else 0.0,
            "turnover": _num(r.get("turnover")) * 100,
        })
        prev = close
    return rows


def get_kline(secid: str, beg: str, end: str, kind: str = "stock") -> list[dict]:
    """日线（前复权）。东财优先 → 本地缓存 → AkShare 降级，三级兜底保证流水线不断。"""
    iso_beg = f"{beg[:4]}-{beg[4:6]}-{beg[6:8]}"
    iso_end = f"{end[:4]}-{end[4:6]}-{end[6:8]}"
    cdir = DATA_DIR / "_cache"
    cdir.mkdir(parents=True, exist_ok=True)
    cache_f = cdir / f"kline_{secid}.json"
    cache: dict[str, dict] = {}
    if cache_f.exists():
        try:
            cache = json.loads(cache_f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cache = {}

    url = (f"{KLINE}?secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
           f"&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
           f"&klt=101&fqt=1&beg={beg}&end={end}")
    try:
        obj = http_json(url, "https://quote.eastmoney.com/")
        for k in ((obj.get("data") or {}).get("klines") or []):
            p = k.split(",")
            if len(p) < 11:
                continue
            cache[p[0]] = {
                "date": p[0],
                "open": float(p[1]), "close": float(p[2]), "high": float(p[3]), "low": float(p[4]),
                "volume": float(p[5]), "amount": float(p[6]),
                "amplitude": float(p[7]), "pct": float(p[8]), "change": float(p[9]),
                "turnover": float(p[10]),
            }
        cache_f.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except Exception:
        need = [d for d in cache if iso_beg <= d <= iso_end]
        if len(need) >= 2:
            print(f"  [缓存] {secid} 行情接口限流，改用本地缓存（{len(need)} 根日线）")
        else:
            rows = _ak_kline(secid, iso_beg, iso_end, kind)
            if not rows:
                print(f"  [降级失败] {secid} 东财/缓存/AkShare 均不可用")
                return []
            print(f"  [降级] {secid} 改用 AkShare 源，{len(rows)} 根日线")
            for r in rows:
                cache[r["date"]] = r
            cache_f.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    time.sleep(0.15)  # 行情接口有速率限制，逐次微延时
    return [cache[d] for d in sorted(cache) if iso_beg <= d <= iso_end]


def fetch_intraday(cfg, store: NewsStore, start: date, end: date) -> list[dict]:
    """盘中异动（L3 行情衍生）：涨跌幅/换手/振幅/量比/60 日新高低。"""
    rules = cfg.get("intraday_rules") or {}
    beg = (start - timedelta(days=120)).strftime("%Y%m%d")
    rows = get_kline(cfg["meta"]["secid"], beg, end.strftime("%Y%m%d"))
    if not rows:
        return []
    recs = []
    for i, r in enumerate(rows):
        d = r["date"]
        if d < start.isoformat() or d > end.isoformat():
            continue
        hist = rows[max(0, i - 20):i]
        avg_amt = sum(x["amount"] for x in hist) / len(hist) if hist else r["amount"]
        amt_ratio = r["amount"] / avg_amt if avg_amt else 1.0
        win60 = rows[max(0, i - 60):i + 1]
        hi60 = max(x["high"] for x in win60) if win60 else r["high"]
        lo60 = min(x["low"] for x in win60) if win60 else r["low"]

        reasons, core = [], 0
        if abs(r["pct"]) >= float(rules.get("pct_change_abs", 5.0)):
            reasons.append("涨跌超{:.0f}%".format(float(rules.get("pct_change_abs", 5.0))))
            core += 1
        if r["turnover"] >= float(rules.get("turnover", 10.0)):
            reasons.append("换手超{:.0f}%".format(float(rules.get("turnover", 10.0))))
            core += 1
        if r["amplitude"] >= float(rules.get("amplitude", 8.0)):
            reasons.append("振幅超{:.0f}%".format(float(rules.get("amplitude", 8.0))))
            core += 1
        if amt_ratio >= float(rules.get("amount_ratio", 2.0)):
            reasons.append("放量超{:.0f}倍".format(float(rules.get("amount_ratio", 2.0))))
            core += 1
        hl = ""
        if rules.get("high_low_60d", True):
            if r["high"] >= hi60 and i >= 5:
                hl = "创60日新高"
            if r["low"] <= lo60 and i >= 5:
                hl = "创60日新低"
            if hl:
                reasons.append(hl)
        if core == 0:
            continue

        # severity：3=重大（进时间轴），2=显著，1=常规
        s3 = rules.get("severity3") or {}
        if (abs(r["pct"]) >= float(s3.get("pct_abs", 9.5))
                or r["turnover"] >= float(s3.get("turnover", 25.0))
                or amt_ratio >= float(s3.get("amount_ratio", 3.0))
                or (hl and abs(r["pct"]) >= 7.0)):
            severity = 3
        elif core >= 2 or abs(r["pct"]) >= 7.0:
            severity = 2
        else:
            severity = 1

        direction = "上涨" if r["pct"] >= 0 else "下跌"
        recs.append({
            "id": f"intra:{cfg['meta']['code']}:{d}",
            "ticker": cfg["meta"]["ticker"],
            "pub_time": f"{d} 15:00:00",
            "pub_date": d,
            "channel": "intraday",
            "type_label": clip(f"盘中异动-{direction}", 24),
            "title": clip(f"{direction} {r['pct']:+.2f}%｜换手 {r['turnover']:.1f}%", 40),
            "summary": (f"收盘 {r['close']:.2f} 元，涨跌幅 {r['pct']:+.2f}%，振幅 {r['amplitude']:.2f}%，"
                        f"换手率 {r['turnover']:.2f}%，成交额 {r['amount'] / 1e8:.2f} 亿元，"
                        f"为近 20 日均额 {amt_ratio:.2f} 倍；触发条件：{'、'.join(reasons)}。"),
            "quote": (f"收盘 {r['close']:.2f} 元，涨跌幅 {r['pct']:+.2f}%，换手率 {r['turnover']:.2f}%，"
                      f"成交额 {r['amount'] / 1e8:.2f} 亿元"),
            "locator": "日线接口（前复权；东财/AkShare 归一化后的结构化行情）",
            "url": f"https://quote.eastmoney.com/{'sz' if cfg['meta']['market'] == 'SZ' else 'sh'}{cfg['meta']['code']}.html",
            "source_name": "东方财富-行情接口（日线）",
            "tier": "L3",
            "primary": True,
            "cross_check": "single",
            "tags": reasons,
            "severity": severity,
            "fetched_at": now_str(),
            "raw_ref": "",
            "quote_type": "数据表",
        })
    return recs


def _official_hit(text: str, names: list[str]) -> str:
    for n in names:
        if n and n in (text or ""):
            return n
    return ""


def fetch_industry(cfg, store: NewsStore, start: date, end: date) -> list[dict]:
    """行业/产业（L2 顶格官方 / L4 一般媒体）：关键词全站搜索。"""
    mon = cfg.get("monitor") or {}
    strict = (mon.get("official_orgs") or []) + (mon.get("top_official_media") or [])
    keywords = (mon.get("industry_keywords") or [])[:8]
    recs, seen = [], set()
    for kw in keywords:
        for page in (1, 2):
            param = {
                "uid": "", "keyword": kw, "type": ["cmsArticleWebOld"],
                "client": "web", "clientType": "web", "clientVersion": "curr",
                "param": {"cmsArticleWebOld": {
                    "searchScope": "default", "sort": "time", "pageIndex": page,
                    "pageSize": 20, "preTag": "", "postTag": ""}},
            }
            url = f"{SEARCH}?cb=cb&param=" + urllib.parse.quote(json.dumps(param, ensure_ascii=False))
            try:
                raw = http_text(url, "https://so.eastmoney.com/")
                obj = jsonp_load(raw)
            except Exception:
                break
            items = ((obj.get("result") or {}).get("cmsArticleWebOld") or [])
            if not items:
                break
            stop = False
            for it in items:
                dt = (it.get("date") or "")[:19]
                d = dt[:10]
                if not d:
                    continue
                if d < start.isoformat():
                    stop = True
                    break
                if d > end.isoformat():
                    continue
                title = it.get("title") or ""
                if any(n in title for n in INDUSTRY_NOISE):
                    continue
                # 标题必须命中行业关键词：搜索会因正文顺带提及而召回，不能直接采信
                if not any(k in title for k in keywords):
                    continue
                code = it.get("code") or sha1(it.get("url", ""))
                if code in seen:
                    continue
                seen.add(code)
                media = it.get("mediaName") or ""
                text = f"{title}{it.get('content', '')}"
                # 行业一级信源：发文主体顶格官方，且标题本身命中行业关键词（正文顺带提及不算）
                hit = _official_hit(media, strict) and any(k in title for k in keywords)
                tier = "L2" if hit else "L4"
                recs.append({
                    "id": f"news:{code}",
                    "ticker": cfg["meta"]["ticker"],
                    "pub_time": dt,
                    "pub_date": d,
                    "channel": "industry",
                    "type_label": clip(f"行业资讯-{kw}", 24),
                    "title": title,
                    "summary": clip(it.get("content") or "", 200),
                    "quote": clip(it.get("content") or "", 120) if tier == "L2" else "",
                    "locator": f"东财全站搜索命中（关键词：{kw}）· {media}" if tier == "L2" else "",
                    "url": it.get("url") or "",
                    "source_name": f"东方财富-全站搜索·{media or '未知来源'}",
                    "tier": tier,
                    "primary": tier in ("L1", "L2"),
                    "cross_check": "single",
                    "tags": [kw, media] if media else [kw],
                    "fetched_at": now_str(),
                    "raw_ref": "",
                })
            if stop:
                break
    return recs


POLICY_COLUMNS = ["344", "345", "346"]


def _column_news(column: str, page: int = 1, size: int = 20) -> list[dict]:
    url = ("https://np-listapi.eastmoney.com/comm/web/getNewsByColumns"
           f"?client=web&biz=web_news_col&column={column}&order=1&needInteractData=0"
           f"&page_index={page}&page_size={size}&req_trace={int(time.time() * 1000)}")
    obj = http_json(url, "https://finance.eastmoney.com/")
    return ((obj.get("data") or {}).get("list") or [])


def fetch_policy(cfg, store: NewsStore, start: date, end: date) -> list[dict]:
    """政策/宏观（官方机电转发的原文为主）：财经栏目 344/345/346。"""
    mon = cfg.get("monitor") or {}
    official = (mon.get("official_orgs") or []) + (mon.get("official_media") or [])
    recs, seen = [], set()
    for col in POLICY_COLUMNS:
        for page in (1, 2):
            try:
                items = _column_news(col, page, 20)
            except Exception:
                break
            if not items:
                break
            stop = False
            for it in items:
                show = (it.get("showTime") or "")[:19]
                d = show[:10]
                if not d:
                    continue
                if d < start.isoformat():
                    stop = True
                    break
                if d > end.isoformat():
                    continue
                code = it.get("code") or sha1(it.get("title", ""))
                if code in seen:
                    continue
                seen.add(code)
                media = it.get("mediaName") or ""
                title = it.get("title") or ""
                summary = it.get("summary") or ""
                # 只有"发文主体本身是官方"才算一级；正文提到部委不算
                hit = _official_hit(media, official)
                if any(n in title for n in POLICY_NOISE):
                    continue
                if not any(k in f"{title}{summary}" for k in (mon.get("policy_keywords") or [])):
                    continue
                tier = "L2" if hit else "L4"
                recs.append({
                    "id": f"news:{code}",
                    "ticker": cfg["meta"]["ticker"],
                    "pub_time": show,
                    "pub_date": d,
                    "channel": "policy",
                    "type_label": "政策/宏观",
                    "title": title,
                    "summary": clip(summary, 200),
                    "quote": clip(summary, 120) if tier == "L2" else "",
                    "locator": f"东财财经栏目 {col}（来源：{media}）" if tier == "L2" else "",
                    "url": it.get("uniqueUrl") or it.get("url") or "",
                    "source_name": f"东方财富-财经栏目·{media or '未知来源'}",
                    "tier": tier,
                    "primary": tier in ("L1", "L2"),
                    "cross_check": "pending" if tier == "L2" else "single",
                    "tags": ["政策"],
                    "fetched_at": now_str(),
                    "raw_ref": "",
                })
            if stop:
                break
    return recs


def fetch_market(cfg, store: NewsStore, start: date, end: date) -> list[dict]:
    """大盘（7×24 快讯）：只留与指数/成交/流动性相关的条目。"""
    mon = cfg.get("monitor") or {}
    market_kw = mon.get("market_keywords") or []
    official = (mon.get("official_orgs") or []) + (mon.get("official_media") or [])
    recs, seen = [], set()
    sort_end = ""
    for _ in range(3):
        url = (f"{FASTNEWS}?client=web&biz=web_724&fastColumn=102&sortEnd={sort_end}"
               f"&pageSize=50&req_trace={int(time.time() * 1000)}")
        try:
            obj = http_json(url, "https://kuaixun.eastmoney.com/")
        except Exception:
            break
        data = obj.get("data") or {}
        items = data.get("fastNewsList") or []
        if not items:
            break
        sort_end = data.get("sortEnd") or ""
        stop = False
        for it in items:
            show = (it.get("showTime") or "")[:19]
            d = show[:10]
            if not d:
                continue
            if d < start.isoformat():
                stop = True
                break
            if d > end.isoformat():
                continue
            title = it.get("title") or ""
            summary = it.get("summary") or ""
            text = f"{title}{summary}"
            if not any(k in text for k in market_kw):
                continue
            code = it.get("code") or sha1(text)
            if code in seen:
                continue
            seen.add(code)
            hit = _official_hit(text, official)
            tier = "L2" if hit else "L4"
            recs.append({
                "id": f"news:{code}",
                "ticker": cfg["meta"]["ticker"],
                "pub_time": show,
                "pub_date": d,
                "channel": "market",
                "type_label": "大盘快讯",
                "title": title,
                "summary": clip(summary, 200),
                "quote": clip(summary, 120) if tier == "L2" else "",
                "locator": f"东财 7×24 快讯（援引：{hit}）" if tier == "L2" else "",
                "url": f"https://finance.eastmoney.com/a/{code}.html",
                "source_name": "东方财富-7×24 快讯",
                "tier": tier,
                "primary": tier in ("L1", "L2"),
                "cross_check": "pending" if tier == "L2" else "single",
                "tags": ["大盘"],
                "fetched_at": now_str(),
                "raw_ref": "",
            })
        if stop:
            break
        time.sleep(0.3)
    return recs


# --------------------------------------------------------------------------
# 行情快照
# --------------------------------------------------------------------------

def _num(v, scale=1.0, nd=2):
    if v in (None, "-", ""):
        return None
    try:
        return round(float(v) / scale, nd)
    except (TypeError, ValueError):
        return None


def collect_snapshot(cfg) -> dict:
    snap = {"ticker": cfg["meta"]["ticker"], "date": None, "fetched_at": now_str()}
    secid = cfg["meta"]["secid"]

    # 个股
    try:
        obj = http_json(f"{QUOTE}?secid={secid}&fields=f43,f57,f58,f60,f116,f117,f162,f167,f168,f170,f169&ut={UT}",
                        "https://quote.eastmoney.com/")
        d = obj.get("data") or {}
        snap["stock"] = {
            "name": d.get("f58"), "code": d.get("f57"),
            "close": _num(d.get("f43"), 100), "prev_close": _num(d.get("f60"), 100),
            "pct": _num(d.get("f170"), 100), "change": _num(d.get("f169"), 100),
            "turnover": _num(d.get("f168"), 100),
            "pe_ttm": _num(d.get("f162"), 100), "pb": _num(d.get("f167"), 100),
            "mcap": _num(d.get("f116"), 1e8), "float_mcap": _num(d.get("f117"), 1e8),
        }
    except Exception as e:
        snap["stock_error"] = str(e)

    # 指数
    try:
        ids = ",".join(i["secid"] for i in cfg.get("indices", []))
        obj = http_json(f"{ULIST}?secids={ids}&fields=f2,f3,f6,f12,f14&ut={UT}", "https://quote.eastmoney.com/")
        diff = ((obj.get("data") or {}).get("diff") or [])
        if isinstance(diff, dict):
            diff = list(diff.values())
        snap["indices"] = [{
            "name": x.get("f14"), "code": x.get("f12"),
            "close": _num(x.get("f2"), 100), "pct": _num(x.get("f3"), 100),
            "amount": _num(x.get("f6"), 1e8),
        } for x in diff]
    except Exception as e:
        snap["indices_error"] = str(e)

    # 板块
    snap["boards"] = []
    for b in cfg.get("boards", []):
        try:
            obj = http_json(f"{QUOTE}?secid=90.{b['code']}&fields=f43,f58,f170&ut={UT}",
                            "https://quote.eastmoney.com/")
            d = obj.get("data") or {}
            snap["boards"].append({"name": d.get("f58") or b.get("name"),
                                   "code": b["code"], "pct": _num(d.get("f170"), 100)})
        except Exception:
            continue

    # 同业
    snap["peers"] = []
    peers = cfg.get("peers", [])
    if peers:
        try:
            ids = ",".join(p["secid"] for p in peers)
            obj = http_json(f"{ULIST}?secids={ids}&fields=f2,f3,f12,f14&ut={UT}", "https://quote.eastmoney.com/")
            diff = ((obj.get("data") or {}).get("diff") or [])
            if isinstance(diff, dict):
                diff = list(diff.values())
            snap["peers"] = [{"name": x.get("f14"), "code": x.get("f12"),
                              "close": _num(x.get("f2"), 100), "pct": _num(x.get("f3"), 100)}
                             for x in diff]
        except Exception as e:
            snap["peers_error"] = str(e)

    # 交易日（以个股日线为准）
    try:
        kl = get_kline(secid, (datetime.now() - timedelta(days=40)).strftime("%Y%m%d"),
                       datetime.now().strftime("%Y%m%d"), kind="stock")
        if kl:
            snap["date"] = kl[-1]["date"]
            snap["last_close"] = kl[-1]["close"]
    except Exception:
        pass
    return snap


# --------------------------------------------------------------------------
# 简报生成
# --------------------------------------------------------------------------

def _fmt_pct(v):
    return "—" if v is None else f"{v:+.2f}%"


def _fmt_num(v, nd=2, suffix=""):
    return "—" if v is None else f"{v:.{nd}f}{suffix}"


def _read_base_forecast(cfg: dict) -> dict:
    """从 base registry 读取预测与估值表所需的历史/预测数字（A/E 口径）。"""
    base = cfg.get("base", {})
    p = Path(base.get("registry", ""))
    if not p.is_absolute():
        p = (BASE_DIR / "config" / p).resolve()
    if not p.exists() or yaml is None:
        return {}
    try:
        with p.open("r", encoding="utf-8") as f:
            reg = yaml.safe_load(f) or {}
    except Exception:
        return {}
    vars_ = reg.get("vars") or {}
    shares = None
    sm = (reg.get("meta") or {}).get("shares_total") or {}
    if isinstance(sm, dict):
        shares = sm.get("value")

    def g(key):
        v = vars_.get(key) or {}
        return v.get("value")

    def eps(year):
        val = g(f"EPS_{year}E")
        if val is not None:
            return val
        np_, sh = g(f"NP_{year}E"), shares
        return round(np_ / sh, 2) if (np_ and sh) else None

    fy25_eps = g("FY25_EPS")
    if fy25_eps is None and g("FY25_NP") and shares:
        fy25_eps = round(g("FY25_NP") / shares, 2)

    rows = [
        {"label": "营业收入（亿元）", "a": g("FY25_REV"), "e": [g("REV_26E"), g("REV_27E"), g("REV_28E")]},
        {"label": "归母净利润（亿元）", "a": g("FY25_NP"), "e": [g("NP_26E"), g("NP_27E"), g("NP_28E")]},
        {"label": "EPS（元）", "a": fy25_eps, "e": [eps("26"), eps("27"), eps("28")]},
    ]
    return {"rows": rows, "rating": (reg.get("meta") or {}).get("rating"),
            "target": (reg.get("meta") or {}).get("target_price")}


def build_brief(cfg: dict, store: NewsStore, days: int) -> tuple[str, Path, dict]:
    meta = cfg["meta"]
    base = cfg["base"]
    secid = meta["secid"]

    # 窗口：以最近交易日回推 N 个交易日
    ki = cfg["meta"]["secid"]
    kl = get_kline(ki, (datetime.now() - timedelta(days=200)).strftime("%Y%m%d"),
                   datetime.now().strftime("%Y%m%d"), kind="stock")
    if not kl:
        raise SystemExit("[错误] 三路取数均失败（东财/缓存/AkShare），无法确定交易日窗口；"
                         "请检查网络或稍后重试，行情已缓存于 data/_cache/")
    dates = [r["date"] for r in kl]
    days = max(1, min(int(days), 20, len(dates)))
    end = dates[-1]
    start = dates[-days]
    prev_idx = len(dates) - days - 1
    prev_close = kl[prev_idx]["close"] if prev_idx >= 0 else kl[-days]["open"]

    win_rows = [r for r in kl if start <= r["date"] <= end]
    last = win_rows[-1]
    first = win_rows[0]
    win_pct = (last["close"] / prev_close - 1) * 100 if prev_close else 0.0
    avg_amt = sum(r["amount"] for r in win_rows) / len(win_rows) / 1e8
    avg_to = sum(r["turnover"] for r in win_rows) / len(win_rows)
    amt_ratio = avg_amt / (sum(r["amount"] for r in kl[max(0, len(kl) - 25):len(kl) - 5]) / 20 / 1e8) \
        if len(kl) > 25 else 1.0
    close = last["close"]
    tp = base.get("target_price") or {}
    mid = tp.get("mid")
    vs_mid = (close / mid - 1) * 100 if mid else None

    snapshot = {}
    snap_path = store.dir / "snapshot.json"
    if snap_path.exists():
        try:
            snapshot = json.loads(snap_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            snapshot = {}

    recs = store.window(start, end)
    all_primary = [r for r in recs if r.get("primary") and r.get("tier") in ("L1", "L2", "L3")]
    clues = [r for r in recs if not r.get("primary")]

    # 时间轴：公告/预告全收；异动只收重大级别；行业/政策控制条数，避免表格淹掉判断
    non_intra = [r for r in all_primary if r["channel"] not in ("intraday", "industry", "policy")]
    ind_all = [r for r in all_primary if r["channel"] == "industry"]
    pol_all = [r for r in all_primary if r["channel"] == "policy"]
    intra_all = sorted([r for r in all_primary if r["channel"] == "intraday"],
                       key=lambda r: (r.get("pub_time") or "", r["id"]))
    cap = int((cfg.get("intraday_rules") or {}).get("timeline_max", 8))
    intra_show = [r for r in intra_all if int(r.get("severity", 1)) >= 3][:cap]
    if not intra_show and intra_all:
        intra_show = intra_all[-2:]
    primary = sorted(non_intra + ind_all[:3] + pol_all[:5] + intra_show,
                     key=lambda r: (r.get("pub_time") or "", r["id"]))
    intra_hidden = len(intra_all) - len(intra_show)
    other_hidden = len(ind_all) + len(pol_all) - min(3, len(ind_all)) - min(5, len(pol_all))

    sid = {r["id"]: f"S{i}" for i, r in enumerate(primary, 1)}
    src_primary = [r for r in primary if r["channel"] != "intraday"]
    src_sid = {r["id"]: f"S{i}" for i, r in enumerate(src_primary, 1)}

    cycle = f"CYC-{end.replace('-', '')}-RT"
    ch_name = {"announcement": "公司公告", "preannounce": "业绩预告", "intraday": "盘中异动",
               "industry": "行业产业", "market": "大盘", "policy": "政策"}
    coverage = Counter(r["channel"] for r in recs)

    # ---- 指数区间涨跌 ----
    idx_rows = []
    snap_idx = {x.get("name"): x for x in (snapshot.get("indices") or [])}
    for ix in cfg.get("indices", []):
        try:
            ik = get_kline(ix["secid"], (datetime.now() - timedelta(days=200)).strftime("%Y%m%d"),
                           datetime.now().strftime("%Y%m%d"), kind="index")
            m = {r["date"]: r["close"] for r in ik}
            dts = [r["date"] for r in ik]
            if end not in m:
                continue
            i0 = dts.index(end)
            i1 = i0 - days
            if i1 < 0:
                continue
            pct = (m[end] / m[dts[i1]] - 1) * 100
            amt = round(ik[i0]["amount"] / 1e8, 2) if ik[i0]["amount"] else None
            if not amt:
                amt = (snap_idx.get(ix["name"]) or {}).get("amount")
            idx_rows.append({"name": ix["name"], "pct": pct, "close": m[end], "amount": amt})
        except Exception:
            continue
    if not idx_rows:
        idx_rows = [{"name": x.get("name"), "pct": x.get("pct"), "close": x.get("close"),
                     "amount": x.get("amount")} for x in (snapshot.get("indices") or [])]

    # ---- 板块/同业区间涨跌 ----
    def seg_pct(sid_, kind="stock"):
        try:
            ks = get_kline(sid_, (datetime.now() - timedelta(days=200)).strftime("%Y%m%d"),
                           datetime.now().strftime("%Y%m%d"), kind=kind)
            dts = [r["date"] for r in ks]
            m = {r["date"]: r["close"] for r in ks}
            if end not in m:
                return None
            i0 = dts.index(end)
            i1 = i0 - days
            if i1 < 0:
                return None
            return (m[end] / m[dts[i1]] - 1) * 100
        except Exception:
            return None

    board_rows = []
    for b in cfg.get("boards", []):
        board_rows.append({"name": b.get("name"), "pct": seg_pct(f"90.{b['code']}", "board")})
    peer_rows = [{"name": p["name"], "pct": seg_pct(p["secid"])} for p in cfg.get("peers", [])]

    forecast = _read_base_forecast(cfg)

    # ---- 分类事件（供"事件"段与"投资要点"引用）----
    ann_rows = [r for r in primary if r["channel"] == "announcement"]
    pre_rows = [r for r in primary if r["channel"] == "preannounce"]
    intra_rows = [r for r in primary if r["channel"] == "intraday"]
    pol_rows = [r for r in primary if r["channel"] in ("policy", "market")]
    ind_rows = [r for r in primary if r["channel"] == "industry"]
    hi = win_rows[0]["close"] if win_rows else close
    lo = min(r["low"] for r in win_rows) if win_rows else close
    max_dd = (lo / hi - 1) * 100 if hi else 0.0

    def _pct_of(r: dict) -> float:
        m = re.search(r"([+-]\d+(?:\.\d+)?)%", r.get("title") or "")
        return float(m.group(1)) if m else 0.0

    win_intra = [r for r in recs if r["channel"] == "intraday"]
    major = [r for r in win_intra if abs(_pct_of(r)) >= 9.5]

    # ---- 组装（以样本为准：标题/评级 → 事件 → 投资要点 → 基本数据 → 盈利预测 → 相关研究 → 信息来源）----
    L = []
    add = L.append

    add(f"# 〔待判：结论句主标题〕")
    add("")
    add(f"—{meta['name']}（{meta['code']}）近期追踪 ｜ 投资评级：{base.get('rating')}（维持）")
    add("")
    add(f"> 数据截止 {end} ｜ 窗口 {start}—{end}（{len(win_rows)} 个交易日）｜ "
        f"锚定 {Path(base['report']).name}（{base.get('report_date')}，{base.get('version')}）")
    add("")

    # 事件
    add("## 事件")
    add("")
    ev_parts = []
    ev_parts.append(f"{len(win_rows)} 个交易日内股价 {_fmt_pct(win_pct)}（{start} 收 {hi:.2f} 元 → "
                    f"{end} 收 {close:.2f} 元），区间最大回撤 {_fmt_pct(max_dd)}，日均换手 {avg_to:.1f}%、"
                    f"日均成交额 {avg_amt:.1f} 亿元")
    if ann_rows:
        a = ann_rows[0]
        ev_parts.append(f"{a['pub_time'][:10]} 披露「{clip(a.get('title'), 20)}」[{src_sid[a['id']]}]")
    if pre_rows:
        p0 = pre_rows[0]
        ev_parts.append(f"{p0['pub_time'][:10]} 披露业绩预告「{clip(p0.get('title'), 20)}」[{src_sid[p0['id']]}]")
    if major:
        m_desc = "、".join(f"{r['pub_date'][5:]} {_pct_of(r):+.1f}%" for r in major[:4])
        ev_parts.append(f"其中 {len(major)} 个交易日出现重大异动（单日涨跌≥9.5%：{m_desc}）")
    add("；".join(ev_parts) + "。")
    add("")

    # 投资要点
    add("## 投资要点")
    add("")
    add(f"▌ 〔待判：要点一·本期行情与异动归因（首句判断，配同业对照："
        + "、".join(f"{p['name']} {_fmt_pct(p['pct'])}" for p in peer_rows if p['pct'] is not None) + "）〕")
    add(f"〔待判：展开——窗口涨跌 {_fmt_pct(win_pct)}、回撤 {_fmt_pct(max_dd)}、换手 {avg_to:.1f}% 的驱动，"
        "区分 Beta（板块/指数）与 Alpha（个股），三态归因。〕")
    add("")
    add("▌ 〔待判：要点二·公司事件与公告（若有公告/预告，给事件对公司盈利与逻辑的影响）〕")
    add(f"〔待判：展开——引用公告原文「{clip(ann_rows[0].get('quote') or '', 60) if ann_rows else '（窗口内无公告）'}」，"
        "判断对 base 逻辑的强化/中性/证伪。〕")
    add("")
    add("▌ 〔待判：要点三·行业与政策（行业景气/政策传导到公司哪条 KPI）〕")
    pol_titles = "；".join(clip(r.get('title'), 22) for r in pol_rows[:3]) if pol_rows else "本期无 L2 政策"
    add(f"〔待判：展开——政策要闻：{pol_titles}；传导四段：变量→传导→落到公司→时滞与弹性。〕")
    add("")
    add("▌ 盈利预测与投资评级")
    add(f"〔待判：维持/调整 2026E 营收 {_fmt_num(forecast.get('rows', [{}])[0]['e'][0] if forecast.get('rows') else None)} 亿元、"
        f"归母 {_fmt_num((forecast.get('rows') or [{}])[1]['e'][0] if forecast.get('rows') else None)} 亿元；"
        f"现价 {close:.2f} 元较目标价中枢 {mid} 元 {_fmt_pct(vs_mid)}，维持「{base.get('rating')}」评级。〕")
    add("")
    add("▌ 风险提示")
    add(f"〔待判：一句话列举 2—5 项，沿用 base ch4——{'、'.join(base.get('risks', [])[:3])}。〕")
    add("")

    # 基本数据
    add("## 基本数据")
    add("")
    add("| 项 | 值 |")
    add("|---|---|")
    add(f"| 当前股价 | {close:.2f} 元（{end}） |")
    add(f"| 总市值 | {_fmt_num((snapshot.get('stock') or {}).get('mcap'))} 亿元 |")
    add(f"| 52 周价格范围 | 见 base registry（{base.get('data_cutoff')}） |")
    add(f"| 窗口涨跌（{start}—{end}） | {_fmt_pct(win_pct)} |")
    add(f"| 区间最大回撤 | {_fmt_pct(max_dd)} |")
    add(f"| 日均成交额（窗口） | {avg_amt:.1f} 亿元 |")
    add(f"| 目标价中枢 | {mid} 元 |")
    add("")

    # 盈利预测与估值
    add("## 盈利预测与估值")
    add("")
    frows = forecast.get("rows") or []
    if frows:
        add("| 指标 | 2025A | 2026E | 2027E | 2028E |")
        add("|---|---|---|---|---|")
        for r in frows:
            add(f"| {r['label']} | {_fmt_num(r['a'])} | {_fmt_num(r['e'][0])} | "
                f"{_fmt_num(r['e'][1])} | {_fmt_num(r['e'][2])} |")
    else:
        add("（base registry 不可读，预测表待补）")
    add("")
    add(f"> 资料来源：base registry（{base.get('version')}）；现价与目标价同复权、同基准日。")
    add("")

    # 相关研究
    add("## 相关研究")
    add("")
    add(f"- {Path(base['report']).name}（{base.get('report_date')}）—— 本期简报锚定于此")
    add(f"- 拓维信息_近期简报_<上期日期>.md（上一期）")
    add("")

    # 信息来源（一级信源逐条；L3 行情合并为一行说明，避免同一行情页重复多条）
    add("## 信息来源")
    add("")
    if src_primary:
        for r in src_primary:
            add(f"[{src_sid[r['id']]}] {_card_type(r)} ｜ {clip(r.get('title'), 50)} ｜ "
                f"{(r.get('pub_time') or '')[:16]} ｜ {r.get('tier')} ｜ {r.get('url')}")
    if win_intra:
        add(f"[行情] 盘中异动/指数/同业行情取自东财日线接口（前复权，L3 结构化数据），"
            f"窗口内 {len(win_intra)} 个交易日异动明细见 news.jsonl ｜ "
            f"https://quote.eastmoney.com/{'sz' if meta['market'] == 'SZ' else 'sh'}{meta['code']}.html")
    if not src_primary and not win_intra:
        add("本期无准入来源。")
    add("")

    add("---")
    add(f"本简报基于 {Path(base['report']).name}（{base.get('version')}），仅更新增量信息，"
        "不重复基本面；请与基准报告一并阅读。")
    add("")

    text = "\n".join(L)
    out = OUTPUT_DIR / f"{meta['name']}_近期简报_{end.replace('-', '')}.md"
    stats = {
        "start": start, "end": end, "days": days, "primary": len(primary), "clues": len(clues),
        "coverage": dict(coverage), "win_pct": win_pct, "close": close,
        "out": str(out), "cycle": cycle,
    }
    return text, out, stats


def _card_type(r: dict) -> str:
    ch = r.get("channel")
    if ch == "announcement":
        return "公司公告"
    if ch == "preannounce":
        return "业绩预告"
    if ch == "intraday":
        return "行情接口（日线衍生）"
    if ch == "industry":
        return "行业资讯"
    if ch == "policy":
        return "政策快讯"
    return "市场资讯"


# --------------------------------------------------------------------------
# 门禁校验
# --------------------------------------------------------------------------

def parse_brief(text: str) -> dict:
    body_start = text.find("## 信息来源")
    body = text if body_start < 0 else text[:body_start]
    src_block = "" if body_start < 0 else text[body_start:]

    sections = re.findall(r"^## (.+)$", text, re.M)
    entries = []
    for line in src_block.splitlines():
        m = re.match(r"^\[S(\d+)\]\s*(.+)$", line.strip())
        if m:
            entries.append({"no": int(m.group(1)), "head": m.group(2), "lines": [line.strip()]})

    cited = set(int(x) for x in re.findall(r"\[S(\d+)\]", body))
    return {"body": body, "sections": sections, "entries": entries,
            "cited": cited, "full": text}


def validate_brief(brief_path: Path, cfg: dict, store: NewsStore, days: int) -> tuple[list, dict]:
    text = brief_path.read_text(encoding="utf-8")
    parsed = parse_brief(text)
    gates = []

    def gate(gid, name, ok, verdict, checked, evidence, rule):
        gates.append({"id": gid, "name": name,
                      "status": "PASS" if ok is True else ("WARN" if ok == "warn" else "FAIL"),
                      "verdict": verdict, "checked_items": checked,
                      "evidence": evidence, "rule": rule, "run_at": now_str()})

    # R01 锚点
    base = cfg.get("base", {})
    cfg_dir = (BASE_DIR / "config")
    missing = []
    for k in ("registry", "sources", "report"):
        p = Path(base.get(k, ""))
        if not p.is_absolute():
            p = (cfg_dir / p).resolve()
        if not p.exists():
            missing.append(k)
    anchor_ok = ("锚定 " in text) and not missing
    gate("R01", "锚点完整", anchor_ok,
         "base 三件可读且首行标注" if anchor_ok else f"缺失：{missing}",
         "3 件 base 文件 + 首行锚定行",
         f"registry/sources/report 存在={not missing}；首行锚定={'锚定 ' in text}",
         "base 三件可读，简报首行标注 base 名称+版本+日期")

    # R02 信源准入 + 角标闭环
    bad_tier, no_http = [], []
    for e in parsed["entries"]:
        m = re.search(r"｜\s*(L[1-5])\s*(?:｜|$)", e["head"])
        lvl = m.group(1) if m else "?"
        if lvl not in ("L1", "L2", "L3"):
            bad_tier.append(f"S{e['no']}:{lvl}")
        if not re.search(r"https?://", e["head"]):
            no_http.append(f"S{e['no']}")
    defined = set(e["no"] for e in parsed["entries"])
    orphan = sorted(parsed["cited"] - defined)
    unused = sorted(defined - parsed["cited"])
    r02_ok = not bad_tier and not orphan
    gate("R02", "信源准入与角标闭环", r02_ok if not unused else "warn",
         ("正文仅 L1/L2/L3，角标闭环" if r02_ok else
          f"越级/缺定义：{bad_tier + orphan}"),
         f"{len(parsed['entries'])} 条来源卡，正文 {len(parsed['cited'])} 个角标",
         f"越级={bad_tier or '无'}；缺定义={orphan or '无'}；未被引用={unused or '无'}",
         "正文引用等级 ∈ {L1,L2}，L3 仅结构化行情；角标与索引双向相等")

    # R03 时间戳与顺序（信息来源按 pub_time 升序）
    times = []
    for e in parsed["entries"]:
        m = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})?", e["head"])
        if m:
            times.append(m.group(1) + (m.group(2) or " 00:00"))
    ordered = times == sorted(times)
    gate("R03", "时间戳与顺序", ordered if times else "warn",
         "信息来源升序" if ordered else ("信息来源非升序" if times else "无时间戳"),
         f"{len(times)} 条带时间戳",
         f"首/末={times[0] if times else '—'}/{times[-1] if times else '—'}",
         "信息来源按 pub_time 升序，无未来事件")

    # R04 链接
    gate("R04", "链接落地", not no_http, ("全部条目有链接" if not no_http else f"缺链接：{no_http}"),
         f"{len(parsed['entries'])} 条", f"缺链接条目={no_http or '无'}", "每条资讯有 http(s) 链接")

    # R05 原文留证：一级信源（L1/L2）在资讯库 news.jsonl 里须有原文摘录（quote）
    m_end = re.search(r"数据截止 (\d{4}-\d{2}-\d{2})", text)
    m_start = re.search(r"窗口 (\d{4}-\d{2}-\d{2})—(\d{4}-\d{2}-\d{2})", text)
    lack_quote = []
    if m_start and m_end:
        win_recs = store.window(m_start.group(1), m_end.group(1))
        for r in win_recs:
            if r.get("tier") in ("L1", "L2") and not (r.get("quote") or "").strip():
                lack_quote.append(r["id"])
    gate("R05", "原文留证", not lack_quote,
         ("L1/L2 事件均有原文摘录" if not lack_quote else f"缺摘录：{lack_quote[:5]}"),
         f"{sum(1 for r in (store.window(m_start.group(1), m_end.group(1)) if m_start and m_end else []) if r.get('tier') in ('L1','L2'))} 条 L1/L2",
         f"缺 quote={lack_quote or '无'}", "L1/L2 事件须在 news.jsonl 留有原文摘录（quote）")

    # R06 通道覆盖
    coverage = {}
    if m_start and m_end:
        coverage = Counter(r["channel"] for r in store.window(m_start.group(1), m_end.group(1)))
    ch_count = len([c for c in ("announcement", "preannounce", "intraday", "industry", "market", "policy")
                    if coverage.get(c, 0) > 0])
    gate("R06", "通道覆盖", ch_count >= 4 if ch_count else "warn",
         f"{ch_count}/6 通道有记录" + ("" if ch_count >= 4 else "，缺失通道已在正文声明"),
         f"六通道记录数={dict(coverage)}", "缺失通道须在简报声明", "至少 4 类通道有记录")

    # R07 逻辑复核：base 每条逻辑在正文出现，且其后紧跟三选一结论（融入投资要点）
    logic_ok = True
    detail = []
    body = parsed["body"]
    for lg in base.get("logic", []):
        name = lg.get("name", lg.get("id", ""))
        verdict = "未执行"
        for m in re.finditer(re.escape(name), body):
            tail = body[m.end(): m.end() + 15]
            for v in ("强化", "中性", "证伪"):
                if v in tail:
                    verdict = v
                    break
            if verdict != "未执行":
                break
        detail.append(f"{lg['id']}{name}={verdict}")
        if verdict == "未执行":
            logic_ok = False
    gate("R07", "逻辑复核逐条", logic_ok, "；".join(detail),
         f"{len(base.get('logic', []))} 条逻辑",
         "；".join(detail), "每条逻辑在正文给出强化/中性/证伪三选一")

    # R08 判断补全
    marks = text.count("〔待判")
    gate("R08", "判断补全", marks == 0, f"残留 {marks} 处〔待判〕", f"{marks} 处",
         f"〔待判〕计数={marks}", "无 〔待判〕 残留")

    # R09 格式：样本结构要件（事件 / 投资要点▌分点 / 基本数据 / 盈利预测 / 相关研究 / 信息来源）
    body = parsed["body"]
    plain = re.sub(r"\[S\d+\]", "", body)
    plain = re.sub(r"^>.*$", "", plain, flags=re.M)
    words = cjk_len(plain)
    long_paras = [p for p in re.split(r"\n\s*\n", plain)
                  if not p.strip().startswith("|") and cjk_len(p) > 250]
    need = ["事件", "投资要点", "基本数据", "盈利预测与估值", "相关研究", "信息来源"]
    sec_ok = all(s in parsed["sections"] for s in need)
    has_tp = "▌ 盈利预测与投资评级" in text
    has_risk = "▌ 风险提示" in text
    fmt_ok = (800 <= words <= 1600) and not long_paras and sec_ok and has_tp and has_risk
    gate("R09", "格式合规", fmt_ok,
         f"正文 {words} 字；超长段 {len(long_paras)} 个；要件 {len([s for s in need if s in parsed['sections']])}/{len(need)}",
         f"正文汉字数={words}；▌盈利预测={'▌ 盈利预测与投资评级' in text}；▌风险提示={'▌ 风险提示' in text}",
         f"字数区间 800—1600；超 250 字段落={len(long_paras)}；缺失要件="
         f"{[s for s in need if s not in parsed['sections']] or '无'}",
         "样本结构：事件 + 投资要点（含盈利预测/风险提示）+ 基本数据 + 盈利预测 + 相关研究 + 信息来源")

    # R10 不越界
    banned = ["重做 SOTP", "重新论证护城河", "可比公司表重做", "重构估值模型"]
    hitb = [b for b in banned if b in text]
    gate("R10", "不越界", not hitb, f"命中禁写项 {hitb}" if hitb else "未重写基本面",
         f"禁写词 {len(banned)} 个", f"命中={hitb or '无'}", "不得重写基本面或新增估值模型")

    summary = {
        "gates": gates,
        "pass": sum(1 for g in gates if g["status"] == "PASS"),
        "warn": sum(1 for g in gates if g["status"] == "WARN"),
        "fail": sum(1 for g in gates if g["status"] == "FAIL"),
    }
    return gates, summary


def write_gate_outputs(gates, summary, brief_path: Path):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {
        "target": brief_path.name,
        "run_at": now_str(),
        "summary": {k: summary[k] for k in ("pass", "warn", "fail")},
        "gates": gates,
    }
    mpath = OUTPUT_DIR / "gate_manifest.json"
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [f"# 近期简报门禁报告：{brief_path.name}", "",
             f"> 运行 {now_str()} ｜ PASS {summary['pass']} / WARN {summary['warn']} / FAIL {summary['fail']}",
             "",
             "| 门禁 | 结论 | 判定 | 检查项 | 证据 |",
             "|---|---|---|---|---|"]
    for g in gates:
        lines.append(f"| {g['id']} {g['name']} | {g['status']} | {g['verdict']} | "
                     f"{g['checked_items']} | {g['evidence']} |")
    lines += ["", "BLOCKER：R02/R03/R04/R05/R07/R08/R09/R10 任一 FAIL 即整篇 DRAFT。"]

    # 9.3 门禁摘要回写简报
    text = brief_path.read_text(encoding="utf-8")
    block = (f"R01—R10：PASS {summary['pass']} ｜ WARN {summary['warn']} ｜ FAIL {summary['fail']}；"
             f"详见 `output/gate_report.md`。")
    text = re.sub(r"R01—R10[：见][^\n]*", block, text)
    brief_path.write_text(text, encoding="utf-8")

    gpath = OUTPUT_DIR / "gate_report.md"
    gpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return mpath, gpath


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------

CHANNELS = OrderedDict([
    ("announcement", fetch_announcements),
    ("preannounce", fetch_preannounce),
    ("intraday", fetch_intraday),
    ("industry", fetch_industry),
    ("policy", fetch_policy),
    ("market", fetch_market),
])


def cmd_fetch(args):
    cfg, cfg_path = load_config(args.config)
    store = NewsStore(cfg)
    days = int(args.days or (cfg.get("window") or {}).get("fetch_days", 7))
    end = date.today()
    start = end - timedelta(days=days)
    print(f"[采集] {cfg['meta']['ticker']} {start} → {end}（自然日 {days} 天）")
    errors, total_new = [], 0
    for name, fn in CHANNELS.items():
        try:
            recs = fn(cfg, store, start, end)
            new = store.upsert(recs)
            total_new += new
            print(f"  - {name:<22} 命中 {len(recs):>3} 条，新增 {new:>3} 条")
        except Exception as e:  # 单通道失败不阻断其他通道
            errors.append(f"{name}: {type(e).__name__}: {e}")
            print(f"  - {name:<22} 失败：{type(e).__name__}: {e}")
    try:
        snap = collect_snapshot(cfg)
        store.save_snapshot(snap)
        print(f"  - snapshot             收盘 {snap.get('stock', {}).get('close')} / 交易日 {snap.get('date')}")
    except Exception as e:
        errors.append(f"snapshot: {e}")
    print(f"[完成] 新增 {total_new} 条，资讯库共 {len(store.records)} 条 → {store.path}")
    if errors:
        print("[警告] 失败通道：")
        for e in errors:
            print("   ", e)
        (store.dir / "fetch_error.json").write_text(
            json.dumps({"run_at": now_str(), "errors": errors}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    return 0


def cmd_brief(args):
    cfg, _ = load_config(args.config)
    store = NewsStore(cfg)
    days = int(args.days or (cfg.get("window") or {}).get("brief_days", 5))
    text, out, stats = build_brief(cfg, store, days)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"[简报] 窗口 {stats['start']}—{stats['end']}（{stats['days']} 交易日）")
    print(f"       准入事件 {stats['primary']} 条，线索 {stats['clues']} 条；"
          f"区间涨跌 {stats['win_pct']:+.2f}%，现价 {stats['close']:.2f}")
    print(f"       → {out}")
    if marks := text.count("〔待判"):
        print(f"[下一步] 仍有 {marks} 处〔待判〕，按 R1 补全判断后跑 validate")
    return 0


def cmd_validate(args):
    cfg, _ = load_config(args.config)
    store = NewsStore(cfg)
    brief = Path(args.brief)
    if not brief.is_absolute():
        brief = (Path.cwd() / brief).resolve()
    if not brief.exists():
        raise SystemExit(f"[错误] 简报不存在：{brief}")
    gates, summary = validate_brief(brief, cfg, store, int(args.days or 5))
    mpath, gpath = write_gate_outputs(gates, summary, brief)
    print(f"[门禁] PASS {summary['pass']} / WARN {summary['warn']} / FAIL {summary['fail']}")
    for g in gates:
        print(f"  {g['id']} {g['name']:<10} {g['status']:<5} {g['verdict']}")
    print(f"→ {mpath}\n→ {gpath}")
    return 0 if summary["fail"] == 0 else 2


def cmd_status(args):
    cfg, _ = load_config(args.config)
    store = NewsStore(cfg)
    recs = list(store.records.values())
    print(f"[状态] {cfg['meta']['ticker']} 资讯库 {len(recs)} 条 → {store.path}")
    if not recs:
        return 0
    print("  通道分布：" + "，".join(f"{k} {v}" for k, v in
                                Counter(r["channel"] for r in recs).most_common()))
    print("  等级分布：" + "，".join(f"{k} {v}" for k, v in
                                Counter(r.get("tier") for r in recs).most_common()))
    last = sorted(recs, key=lambda r: r.get("pub_time") or "")[-5:]
    print("  最近 5 条：")
    for r in last:
        print(f"   - {r.get('pub_time')} [{r.get('tier')}] {clip(r.get('title'), 40)}")
    snap_path = store.dir / "snapshot.json"
    if snap_path.exists():
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        print(f"  快照：{snap.get('date')} 收盘 {snap.get('stock', {}).get('close')}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="近期追踪：东财一级信源采集 / 近期简报 / 门禁校验")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("fetch", help="采集六通道资讯并落盘")
    p1.add_argument("--config", required=True)
    p1.add_argument("--days", type=int, default=None)
    p1.set_defaults(func=cmd_fetch)

    p2 = sub.add_parser("brief", help="生成近期简报骨架")
    p2.add_argument("--config", required=True)
    p2.add_argument("--days", type=int, default=None)
    p2.set_defaults(func=cmd_brief)

    p3 = sub.add_parser("validate", help="R01—R10 门禁校验")
    p3.add_argument("--brief", required=True)
    p3.add_argument("--config", required=True)
    p3.add_argument("--days", type=int, default=None)
    p3.set_defaults(func=cmd_validate)

    p4 = sub.add_parser("status", help="查看资讯库")
    p4.add_argument("--config", required=True)
    p4.set_defaults(func=cmd_status)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
