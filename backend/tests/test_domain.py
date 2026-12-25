"""领域层单测：纯函数计算、准入规则（T02–T05）、量化契约与审查规则。"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest

from app.domain import finance
from app.domain.admission import AdmissionContext, admit_evidence, resolve_variables, verify_claims
from app.domain.finance import CalcMissing
from app.domain.review import review_scenario_language
from app.domain.schemas import (
    Block,
    Calculation,
    ClaimDraft,
    Evidence,
    Locator,
    Snapshot,
    Source,
    Subject,
    Variable,
)
from app.quant import DisabledQuant, QuantRequest, QuantResult, QuantSignal, validate_quant_result

TZ = "+08:00"


def dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def make_source(source_id="SRC-1", **kw) -> Source:
    base = dict(
        source_id=source_id,
        publisher="测试发布者",
        origin_id=f"ORIG-{source_id}",
        title="测试材料",
        doc_type="announcement",
        disclosed_at=dt(f"2026-03-25T08:00:00{TZ}"),
        simulated=True,
    )
    base.update(kw)
    return Source(**base)


def make_evidence(eid="EVD-1", source_id="SRC-1", quote="公司销量 100 万件。", **kw) -> Evidence:
    base = dict(
        evidence_id=eid,
        source_id=source_id,
        company="DEMO01",
        quote=quote,
        locator=Locator(locator_type="pdf_page", page=12, quote=quote),
        metric="volume",
    )
    base.update(kw)
    return Evidence(**base)


CTX = AdmissionContext(subject=Subject(market="DEMO", ticker="DEMO01", name="甲公司"), as_of=dt(f"2026-12-18T15:00:00{TZ}"))


# ---------------------------------------------------------------------------
# 计算引擎
# ---------------------------------------------------------------------------


def test_garbled_fragments_excluded_without_losing_other_pages():
    src = make_source()
    clean = make_evidence(quote="营业收入\t100万元\n毛利率 20%")
    bad = [make_evidence("EVD-2", quote="乱码\x13\x10"), make_evidence("EVD-3", quote="数字\ufffd")]
    result = admit_evidence([clean, *bad], {src.source_id: src}, CTX)
    assert [e.evidence_id for e in result.admitted] == ["EVD-1"]
    assert len(result.rejected) == 2
    assert all("乱码" in e.admission_reason for e in result.rejected)


def test_sample_b_calculations():
    volume = Decimal("1000000")
    base_price = Decimal("10")
    uvc = Decimal("7")
    fixed = Decimal("1000000")

    base = finance.simplified_operating_profit(volume, base_price, uvc, fixed)
    assert base.revenue == Decimal("10000000")
    assert base.profit == Decimal("2000000")

    v1_price = finance.scenario_price(base_price, Decimal("0.05"))
    v1 = finance.simplified_operating_profit(volume, v1_price, uvc, fixed)
    assert v1_price == Decimal("10.5")
    assert v1.revenue == Decimal("10500000")
    assert v1.profit == Decimal("2500000")
    assert finance.meets_target(v1.profit, Decimal("2300000")) is True

    v2_price = finance.scenario_price(base_price, Decimal("0.02"))
    v2 = finance.simplified_operating_profit(volume, v2_price, uvc, fixed)
    assert v2_price == Decimal("10.2")
    assert v2.revenue == Decimal("10200000")
    assert v2.profit == Decimal("2200000")
    assert finance.meets_target(v2.profit, Decimal("2300000")) is False
    assert v1.profit - v2.profit == Decimal("300000")
    assert v2.profit - base.profit == Decimal("200000")
    assert Decimal("2300000") - v2.profit == Decimal("100000")

    threshold, change = finance.threshold_price(uvc, fixed, Decimal("2300000"), volume, base_price)
    assert threshold == Decimal("10.3")
    assert change == Decimal("0.03")
    # 阈值正好 3% 时应达标（使用未舍入值）
    at_threshold = finance.simplified_operating_profit(volume, base_price * (Decimal(1) + change), uvc, fixed)
    assert at_threshold.profit == Decimal("2300000")
    assert finance.meets_target(at_threshold.profit, Decimal("2300000")) is True


def test_sample_a_revenue_sensitivity():
    sens = finance.revenue_sensitivity(Decimal("100"), Decimal("10"), Decimal("0.10"))
    assert sens.segment_weight == Decimal("0.10")
    assert sens.segment_delta == Decimal("1")
    assert sens.new_revenue == Decimal("101")
    assert sens.revenue_growth == Decimal("0.01")


def test_calc_missing_conditions():
    with pytest.raises(CalcMissing) as exc:
        finance.yoy(Decimal("10"), Decimal("0"))
    assert "基数为零" in exc.value.reason
    with pytest.raises(CalcMissing):
        finance.ocf_to_net_profit(Decimal("100"), Decimal("-5"))
    with pytest.raises(CalcMissing):
        finance.gross_margin(Decimal("0"), Decimal("1"))
    with pytest.raises(CalcMissing):
        finance.threshold_price(Decimal("7"), Decimal("100"), Decimal("10"), Decimal("0"))
    with pytest.raises(CalcMissing):
        finance.simple_pe(Decimal("10"), Decimal("100"), Decimal("-1"))
    with pytest.raises(CalcMissing):
        finance.simplified_operating_profit(None, Decimal("10"), Decimal("7"), Decimal("1"))
    assert finance.simple_pe(Decimal("10"), Decimal("100"), Decimal("50")) == Decimal("20")


def test_display_rounding_and_percent():
    assert finance.display(Decimal("10.305"), 2) == "10.31"
    assert finance.display_percent(Decimal("0.10")) == "10%"
    assert finance.display_percent(Decimal("0.1234")) == "12.34%"
    value, unit, note = finance.convert_unit(Decimal("100"), "万元")
    assert value == Decimal("1000000") and unit == "元" and "换算" in note


# ---------------------------------------------------------------------------
# T02 时点版本
# ---------------------------------------------------------------------------


def test_t02_time_version_selection():
    src = make_source(revised_at=dt(f"2026-05-20T08:00:00{TZ}"))
    v1 = make_evidence("EVD-V1", quote="售价 10 元。", metric="price", revision=1)
    v2 = make_evidence("EVD-V2", quote="售价 11 元。", metric="price", revision=2)

    # 2 月：均不可见
    feb = AdmissionContext(subject=CTX.subject, as_of=dt(f"2026-02-01T15:00:00{TZ}"))
    out = admit_evidence([v1, v2], {src.source_id: src}, feb)
    assert out.admitted == []
    assert all("不可知" in r.admission_reason or "尚未可知" in r.admission_reason for r in out.rejected)

    # 4 月：只用原版本
    apr = AdmissionContext(subject=CTX.subject, as_of=dt(f"2026-04-15T15:00:00{TZ}"))
    out = admit_evidence([v1, v2], {src.source_id: src}, apr)
    assert [e.evidence_id for e in out.admitted] == ["EVD-V1"]
    assert "原版本" in out.admitted[0].admission_reason
    assert any("尚未可知" in r.admission_reason for r in out.rejected)

    # 6 月：使用修订版并标明；原版本不再作为事实
    jun = AdmissionContext(subject=CTX.subject, as_of=dt(f"2026-06-15T15:00:00{TZ}"))
    out = admit_evidence([v1, v2], {src.source_id: src}, jun)
    assert [e.evidence_id for e in out.admitted] == ["EVD-V2"]
    assert "修订版" in out.admitted[0].admission_reason
    assert any("原版本不再作为事实" in r.admission_reason for r in out.rejected)


# ---------------------------------------------------------------------------
# T03 来源独立性
# ---------------------------------------------------------------------------


def test_t03_reprints_clue_and_missing_date():
    s1 = make_source("SRC-A", origin_id="ORIG-SAME")
    s2 = make_source("SRC-B", origin_id="ORIG-SAME", publisher="转载媒体")
    s3 = make_source("SRC-C", origin_id="ORIG-SAME", publisher="另一转载")
    clue = make_source("SRC-CLUE", origin_id="ORIG-CLUE", doc_type="web_summary")
    no_date = make_source("SRC-NODATE", origin_id="ORIG-NODATE", disclosed_at=None)

    evs = [
        make_evidence("EVD-A", "SRC-A", quote="公司销量 100 万件。"),
        make_evidence("EVD-B", "SRC-B", quote="公司销量 100 万件。"),
        make_evidence("EVD-C", "SRC-C", quote="公司销量 100 万件。"),
        make_evidence("EVD-CLUE", "SRC-CLUE", quote="据说公司销量大涨。"),
        make_evidence("EVD-NODATE", "SRC-NODATE", quote="公司销量 100 万件。"),
    ]
    sources = {s.source_id: s for s in [s1, s2, s3, clue, no_date]}
    out = admit_evidence(evs, sources, CTX)
    assert [e.evidence_id for e in out.admitted] == ["EVD-A"]
    assert out.independent_source_count == 1
    reasons = {r.evidence_id: r.admission_reason for r in out.rejected}
    assert "转载仅计一源" in reasons["EVD-B"] and "转载仅计一源" in reasons["EVD-C"]
    assert "仅作线索" in reasons["EVD-CLUE"]
    assert "缺少披露日期" in reasons["EVD-NODATE"]


# ---------------------------------------------------------------------------
# T04 口径匹配
# ---------------------------------------------------------------------------


def test_t04_caliber_normalization_and_conflicts():
    ev = make_evidence("EVD-1", quote="固定成本 100 万元。", metric="fixed_cost")
    admitted = [ev.model_copy(update={"admission_status": "admitted"})]

    # 万元 → 元 可转换
    v_wan = Variable(variable_key="fixed_cost_cny", value=Decimal("100"), unit="万元", period="FY2025", period_type="annual", value_type="actual", source_evidence_id="EVD-1")
    res = resolve_variables([v_wan], admitted, {})
    assert len(res.accepted) == 1
    assert res.accepted[0].value == Decimal("1000000") and res.accepted[0].unit == "元"
    assert any("换算" in n for n in res.notes)

    # 累计 vs 单季 → 冲突并列，不进入基准
    v_cum = Variable(variable_key="revenue_cny", value=Decimal("100"), unit="元", period="2025Q1", period_type="cumulative", value_type="actual", source_evidence_id="EVD-1")
    v_q = Variable(variable_key="revenue_cny", value=Decimal("100"), unit="元", period="2025Q1", period_type="single_quarter", value_type="actual", source_evidence_id="EVD-1")
    res = resolve_variables([v_cum, v_q], admitted, {})
    assert res.accepted == []
    assert len(res.conflicts) == 1 and "累计与单季" in res.conflicts[0]["reason"]

    # 实绩与预测并列保留，预测不进入基准事实
    v_act = Variable(variable_key="price_cny", value=Decimal("10"), unit="元", period="FY2025", period_type="annual", value_type="actual", source_evidence_id="EVD-1")
    v_fc = Variable(variable_key="price_cny", value=Decimal("12"), unit="元", period="FY2025", period_type="annual", value_type="forecast", source_evidence_id="EVD-1")
    res = resolve_variables([v_act, v_fc], admitted, {})
    types = sorted(v.value_type for v in res.accepted)
    assert types == ["actual", "forecast"]
    assert any("实绩与预测并列" in n for n in res.notes)

    # 不可转换单位混合 → 冲突
    v_u1 = Variable(variable_key="capacity", value=Decimal("100"), unit="件", period="FY2025", period_type="annual", value_type="actual", source_evidence_id="EVD-1")
    v_u2 = Variable(variable_key="capacity", value=Decimal("5"), unit="吨", period="FY2025", period_type="annual", value_type="actual", source_evidence_id="EVD-1")
    res = resolve_variables([v_u1, v_u2], admitted, {})
    assert res.accepted == [] and "单位" in res.conflicts[0]["reason"]

    # 来源未准入 → 撤回
    v_bad = Variable(variable_key="price_cny", value=Decimal("10"), unit="元", source_evidence_id="EVD-NOT-ADMITTED")
    res = resolve_variables([v_bad], admitted, {})
    assert res.accepted == [] and len(res.withdrawn) == 1


# ---------------------------------------------------------------------------
# T05 论断与原文一致性
# ---------------------------------------------------------------------------


def test_t05_claim_quote_support():
    ev = make_evidence("EVD-VOL", quote="报告期内，公司核心产品销量 100 万件。").model_copy(update={"admission_status": "admitted"})
    bad = ClaimDraft(text="公司产品涨价 10%", claim_type="disclosed_fact", support_evidence_ids=["EVD-VOL"])
    good = ClaimDraft(text="公司核心产品销量 100 万件", claim_type="disclosed_fact", support_evidence_ids=["EVD-VOL"])
    ghost = ClaimDraft(text="公司销量 100 万件", claim_type="disclosed_fact", support_evidence_ids=["EVD-NOPE"])
    results = verify_claims([bad, good, ghost], [ev], task_id="T-FACTS")
    assert results[0]["verified"] is False and results[0]["human_review"] is True
    assert any("未支持" in i for i in results[0]["issues"])
    assert results[1]["verified"] is True
    assert results[2]["verified"] is False and any("不存在" in i for i in results[2]["issues"])

    # 综合论断引用多条证据：要素分别落在不同证据原文中，并集可支持即通过
    ev2 = make_evidence("EVD-PRICE", quote="2025年度公司产品平均售价为 10 元/件。").model_copy(update={"admission_status": "admitted"})
    merged = ClaimDraft(
        text="公司产品销量 100 万件且平均售价 10 元/件",
        claim_type="disclosed_fact",
        support_evidence_ids=["EVD-VOL", "EVD-PRICE"],
    )
    only_one = ClaimDraft(
        text="公司产品销量 100 万件且平均售价 10 元/件",
        claim_type="disclosed_fact",
        support_evidence_ids=["EVD-VOL"],
    )
    res2 = verify_claims([merged, only_one], [ev, ev2], task_id="T-FACTS")
    assert res2[0]["verified"] is True
    assert res2[1]["verified"] is False and any("数字 10" in i for i in res2[1]["issues"])


# ---------------------------------------------------------------------------
# 量化契约（T09 端口部分）
# ---------------------------------------------------------------------------


def make_quant_request() -> QuantRequest:
    return QuantRequest(
        request_id="Q-001",
        run_id="RUN-002",
        hypothesis_id="H-PRICE-01",
        evidence_set_id="EVSET-002",
        as_of=dt(f"2026-12-18T15:00:00{TZ}"),
        market="CN",
        question="行业内毛利率同比改善后，未来60个交易日的行业相对收益分布如何？",
        signal=QuantSignal(id="gross_margin_yoy_delta", version="1"),
        universe_id="cn_peer_group_pit_v1",
        benchmark_id="cn_industry_total_return_v1",
        horizon_trading_days=[20, 60],
        dataset_snapshot_id="PIT-DEMO-01",
        input_revision="H-PRICE-01@2",
        timeout_ms=10000,
    )


@pytest.mark.asyncio
async def test_t09_quant_contract_and_disabled():
    req = make_quant_request()
    res = await DisabledQuant().analyze(req)
    assert res.status == "disabled" and res.reason and res.results == [] and res.provenance is None

    # 非 ok 必须给原因且 results 为空
    with pytest.raises(Exception):
        QuantResult(request_id="Q-001", hypothesis_id="H-PRICE-01", input_revision="H-PRICE-01@2", status="insufficient_data", reason="", results=[])
    with pytest.raises(Exception):
        QuantResult(
            request_id="Q-001", hypothesis_id="H-PRICE-01", input_revision="H-PRICE-01@2", status="timeout", reason="超时",
            results=[{"horizon_trading_days": 20, "n_effective": 1, "sample_start": "2020-01-01", "sample_end": "2021-01-01", "metric": "x", "estimate": 0.1}],
        )
    # ok 必须带 provenance 与显式估计值（真实零值也须显式给出 0）
    with pytest.raises(Exception):
        QuantResult(request_id="Q-001", hypothesis_id="H-PRICE-01", input_revision="H-PRICE-01@2", status="ok", results=[])

    # 修订号不匹配 → 拒绝归并
    mismatched = res.model_copy(update={"input_revision": "H-PRICE-01@1"})
    ok, reason = validate_quant_result(req, mismatched)
    assert ok is False and "修订号" in reason


# ---------------------------------------------------------------------------
# 审查规则
# ---------------------------------------------------------------------------


def test_review_rules():
    blocks = [Block(block_id="B1", kind="answer", text_template="利润已经上涨 10%")]
    issues = review_scenario_language(blocks)
    assert issues and issues[0].rule_no == "R-SCEN-001" and issues[0].impact == "block"


def test_metric_dictionary_separates_income_profit_and_dates():
    from app.domain.metrics import canonical_key, period_key
    assert canonical_key("营收") == canonical_key("OPERATE_INCOME")
    assert len({canonical_key(k) for k in ["营业总收入", "营业收入", "主营业务收入", "电子布收入"]}) == 4
    assert len({canonical_key(k) for k in ["净利润", "归母净利", "扣非净利润"]}) == 3
    assert period_key("FY2025") == period_key("2025年") == "2025-12-31"


def test_metric_scope_and_forecast_never_replace_actual():
    from app.domain.metrics import baseline, incompatible_inputs
    actual = Variable(variable_key="归母净利", value=Decimal("1"), unit="亿元", period="FY2025", consolidation="合并")
    estimate = actual.model_copy(update={"value_type": "forecast", "value": Decimal("2")})
    resolved = resolve_variables([estimate, actual], [])
    key = "net_profit_attributable_cny"
    assert baseline(resolved.accepted)[key].value == Decimal("100000000")
    assert not baseline([estimate])
    for change in [{"currency": "USD"}, {"consolidation": "母公司"}, {"segment": "其他业务"}]:
        different = actual.model_copy(update=change)
        result = resolve_variables([actual, different], [])
        assert result.conflicts and not result.accepted
    assert incompatible_inputs([actual, actual.model_copy(update={"period": "FY2024"})])
    assets = Variable(variable_key="总资产", unit="万元", value=Decimal("1"), period="2025-12-31")
    assert resolve_variables([assets], []).accepted[0].period_type == "point_in_time"
