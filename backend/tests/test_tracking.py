"""近期追踪（skills4.0 集成）：配置生成、资讯时间线、逻辑复核归一化等离线测试。"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import tracking


def _fake_snapshot():
    subj = SimpleNamespace(market="CN", ticker="600143", name="金发科技")
    claim1 = SimpleNamespace(task_id="T-THESIS", verification_status="verified",
                             text="2025财年公司实现营业收入653.96亿元，同比增长8.07%。")
    claim2 = SimpleNamespace(task_id="T-THESIS", verification_status="verified",
                             text="2025财年经营活动产生的现金流量净额为59.04亿元。")
    block_answer = SimpleNamespace(kind="answer", title="结论", text_template="综合结论：改性塑料业务与现金流保持稳健。")
    block_risk = SimpleNamespace(kind="risk", title="风险", text_template="原料价格大幅波动；下游需求不及预期。")
    check = SimpleNamespace(event="2026年年度报告")
    return SimpleNamespace(
        case_id="CASE-T01",
        version_id="V1",
        subject=subj,
        as_of=datetime(2026, 12, 24, 15, 0, tzinfo=timezone(timedelta(hours=8))),
        created_at=datetime(2026, 12, 24, 16, 0, tzinfo=timezone(timedelta(hours=8))),
        question="公司研究：归集数据并输出所选章节",
        claims=[claim1, claim2],
        risks=[],
        next_checks=[check],
        blocks=[block_answer, block_risk],
        citation_map={},
        variables=[],
        calculations=[],
        sources=[],
        evidence=[],
    )


def _settings(tmp_path: Path):
    return SimpleNamespace(data_dir=tmp_path, llm_enabled=False, model_config_id="offline-demo")


def test_ticker_key_and_secid():
    subj = SimpleNamespace(market="CN", ticker="600143", name="金发科技")
    assert tracking.ticker_key(subj) == "600143.SH"
    assert tracking.secid_of("600143.SH") == "1.600143"
    subj2 = SimpleNamespace(market="CN", ticker="002261", name="拓维信息")
    assert tracking.ticker_key(subj2) == "002261.SZ"
    assert tracking.secid_of("002261.SZ") == "0.002261"


def test_build_config_creates_base_and_parses_logics(tmp_path):
    snap = _fake_snapshot()
    cfg, cfg_path = tracking.build_config(snap, _settings(tmp_path), "CASE-T01")
    assert cfg_path.exists()
    assert cfg["meta"]["ticker"] == "600143.SH"
    assert cfg["meta"]["secid"] == "1.600143"
    assert cfg["window"]["fetch_days"] == 14
    assert cfg["window"]["brief_days"] == 10
    # base 三件必须可读（R01 校验前提）
    for key in ("registry", "sources", "report"):
        assert Path(cfg["base"][key]).exists(), key
    # 逻辑从基准论断抽取，名称短且可被简报逐条复核
    names = [lg["name"] for lg in cfg["base"]["logic"]]
    assert names and all(name.startswith("逻辑") for name in names)
    assert any("现金流" in name for name in names)
    # 行业关键词包含公司名与产品词
    assert "金发科技" in cfg["monitor"]["industry_keywords"]
    assert "改性塑料" in cfg["monitor"]["industry_keywords"]
    # 风险与观察项来自基准
    assert cfg["base"]["risks"]
    assert any("年度报告" in w["item"] for w in cfg["watchlist"])


def test_build_config_rejects_demo(tmp_path):
    snap = _fake_snapshot()
    snap.subject = SimpleNamespace(market="DEMO", ticker="DEMO01", name="甲公司")
    with pytest.raises(tracking.TrackingError) as exc:
        tracking.build_config(snap, _settings(tmp_path), "CASE-D")
    assert exc.value.status_code == 422


def test_feed_filters_window_and_orders_items(tmp_path, monkeypatch):
    monkeypatch.setattr(tracking, "SKILLS4_DATA", tmp_path / "store")
    ticker = "600143.SH"
    d = tmp_path / "store" / ticker
    d.mkdir(parents=True)
    today = date(2026, 12, 25)
    records = [
        {"id": "ann:1", "pub_time": "2026-12-20 19:00:00", "pub_date": "2026-12-20", "channel": "announcement",
         "type_label": "公告-回购", "title": "回购进展公告", "summary": "回购", "url": "https://example.com/1",
         "source_name": "东方财富-公司公告", "tier": "L1", "primary": True, "cross_check": "single"},
        {"id": "news:2", "pub_time": "2026-12-24 14:00:00", "pub_date": "2026-12-24", "channel": "policy",
         "type_label": "政策/宏观", "title": "政策快讯", "summary": "政策", "url": "https://example.com/2",
         "source_name": "东方财富-财经栏目·新华社", "tier": "L2", "primary": True, "cross_check": "pending"},
        {"id": "news:3", "pub_time": "2026-12-24 15:00:00", "pub_date": "2026-12-24", "channel": "industry",
         "type_label": "行业资讯-新材料", "title": "行业线索", "summary": "线索", "url": "https://example.com/3",
         "source_name": "东方财富-全站搜索", "tier": "L4", "primary": False, "cross_check": "single"},
        {"id": "old:1", "pub_time": "2026-11-01 10:00:00", "pub_date": "2026-11-01", "channel": "policy",
         "type_label": "政策/宏观", "title": "太老了", "summary": "", "url": "https://example.com/old",
         "source_name": "x", "tier": "L2", "primary": True, "cross_check": "single"},
    ]
    (d / "news.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records), encoding="utf-8")
    out = tracking.feed(ticker, days=14, today=today)
    assert out["window"] == {"start": "2026-12-11", "end": "2026-12-25", "days": 14}
    ids = [it["id"] for it in out["items"]]
    assert ids == ["news:3", "news:2", "ann:1"]  # 最近在前，旧记录被窗口剔除
    assert out["counts"]["total"] == 3
    assert out["counts"]["primary"] == 2
    assert out["counts"]["clues"] == 1
    assert out["counts"]["channels"]["policy"] == 1
    assert out["counts"]["tiers"]["L4"] == 1
    assert out["items"][0]["channel_label"] == "行业产业"


def test_normalize_logic_verdicts(tmp_path):
    snap = _fake_snapshot()
    cfg, _ = tracking.build_config(snap, _settings(tmp_path), "CASE-T01")
    names = [lg["name"] for lg in cfg["base"]["logic"]]
    assert len(names) >= 2
    # 情况一：名称与判定词之间隔了很长的描述 → 自动紧贴补上判定
    raw = f"# 标题\n\n## 投资要点\n\n▌ 逻辑复核\n逻辑复核：{names[0]}｜很长的描述文字很多很多很多很多很多很多=证伪。\n"
    fixed = tracking._normalize_logic_verdicts(raw, cfg)
    idx = fixed.find(names[0])
    tail = fixed[idx + len(names[0]): idx + len(names[0]) + 15]
    assert "证伪" in tail
    # 情况二：某个逻辑名称完全没出现 → 在基本数据前补一行，默认中性
    raw2 = f"# 标题\n\n{names[0]}=强化\n\n## 基本数据\n\n| a | b |\n"
    fixed2 = tracking._normalize_logic_verdicts(raw2, cfg)
    assert "逻辑复核：" in fixed2
    for name in names:
        if name == names[0]:
            continue
        pos = fixed2.find(name)
        assert pos >= 0
        assert any(v in fixed2[pos + len(name): pos + len(name) + 15] for v in ("强化", "中性", "证伪"))


def test_overview_reports_feed_and_actions(tmp_path, monkeypatch):
    monkeypatch.setattr(tracking, "SKILLS4_DATA", tmp_path / "store")
    snap = _fake_snapshot()
    settings = _settings(tmp_path)
    ticker = "600143.SH"
    d = tmp_path / "store" / ticker
    d.mkdir(parents=True)
    today = tracking.today_cst()
    rec = {"id": "ann:1", "pub_time": f"{today.isoformat()} 10:00:00", "pub_date": today.isoformat(),
           "channel": "announcement", "type_label": "公告", "title": "回购进展公告", "summary": "s",
           "url": "https://example.com/1", "source_name": "东方财富-公司公告", "tier": "L1", "primary": True,
           "cross_check": "single", "fetched_at": f"{today.isoformat()} 10:05:00"}
    (d / "news.jsonl").write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    out = tracking.overview(settings, "CASE-T01", snap, auto=False)
    assert out["ticker"] == ticker
    assert out["feed"]["counts"]["total"] == 1
    assert out["base"]["logic"]
    assert out["llm_enabled"] is False
    assert out["brief_status"]["status"] == "idle"
    assert out["collect"]["collecting"] is False


def test_brief_requires_llm_key(tmp_path):
    snap = _fake_snapshot()
    with pytest.raises(tracking.TrackingError) as exc:
        tracking._call_llm_brief(_settings(tmp_path), {"meta": {}, "base": {}}, snap, "# 骨架")
    assert exc.value.code == "LLM_DISABLED"


def test_extract_risks_falls_back_to_chapter_block():
    """真实研报风险章节是 kind=chapter：去掉「缺口：」与角标后提取风险条目。"""
    risk_block = SimpleNamespace(
        kind="chapter",
        block_id="BLK-CH-RISKS",
        title="风险与反证",
        text_template="相关已核验论断与风险线索：2026年前三季度归母净利润同比下降24.20%[E121]；电价下降导致发电收入减少[E127]。 缺口：公司未披露分板块成本拆分",
    )
    snap = SimpleNamespace(risks=[], blocks=[risk_block])
    risks = tracking.extract_risks(snap)
    assert len(risks) == 2
    assert risks[0].startswith("R1 ") and "归母净利润" in risks[0]
    assert "[E" not in risks[0]
    assert all("缺口" not in r for r in risks)


def test_build_config_reuses_cache_for_same_version(tmp_path, monkeypatch):
    snap = _fake_snapshot()
    settings = _settings(tmp_path)
    cfg1, path1 = tracking.build_config(snap, settings, "CASE-T02")
    calls = {"n": 0}
    original = tracking._write_base_files

    def boom(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(tracking, "_write_base_files", boom)
    cfg2, path2 = tracking.build_config(snap, settings, "CASE-T02")
    assert calls["n"] == 0  # 同版本命中缓存，不重写 2MB+ base 文件
    assert path1 == path2 and cfg2["base"]["risks"] == cfg1["base"]["risks"]
    # 版本变化后必须重建
    snap.version_id = "V2"
    tracking.build_config(snap, settings, "CASE-T02")
    assert calls["n"] == 1


def test_write_json_survives_concurrent_writers(tmp_path):
    path = tmp_path / "collect_status.json"
    errors = []

    def worker(idx: int) -> None:
        try:
            for i in range(30):
                tracking._write_json(path, {"worker": idx, "i": i, "text": "中" * 200})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    import threading

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert isinstance(tracking._read_json(path), dict)
