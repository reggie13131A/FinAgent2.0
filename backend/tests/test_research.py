"""研究员工厂兼容测试：结构化输出修复一次、预算超限退出、无密钥服务限制。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage

from app.config import Settings
from app.domain.schemas import Brief, Subject
from app.research import (
    BudgetExceeded,
    DeepSeekResearcher,
    DemoResearcher,
    Toolbox,
    create_researcher,
)
from app.store import Store
from app.use_cases import TASKS

TZ = timezone.utc


class FakeAgent:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def invoke(self, state):
        self.calls += 1
        content = self.responses.pop(0) if self.responses else "not json"
        return {"messages": [AIMessage(content=content)]}


VALID_BATCH = {
    "task_id": "T-FACTS",
    "claims": [
        {"text": "公司销量 100 万件", "claim_type": "disclosed_fact", "support_evidence_ids": ["E1"], "oppose_evidence_ids": [], "dispute_reason": None}
    ],
    "hypotheses": [],
    "candidate_variables": [],
    "counter_evidence": [],
    "gaps": [],
    "next_checks": [],
}


def _setup(tmp_path: Path, max_model: int = 4):
    settings = Settings(
        llm_provider="deepseek",
        deepseek_api_key="sk-test",
        data_dir=tmp_path,
        fixtures_path=Path(__file__).resolve().parents[2] / "fixtures" / "demo_materials.json",
    )
    store = Store(tmp_path / "research.db")
    store.create_budget("BUD-1", "RUN-1", max_model, 8)
    brief = Brief(
        brief_id="B-1",
        mode="verify",
        subject=Subject(market="CN", ticker="600000", name="浦发银行"),
        as_of=datetime(2026, 12, 18, 15, 0, tzinfo=TZ),
        question="销量是否增长？",
        budget_id="BUD-1",
        required_task_ids=["T-FACTS"],
    )
    toolbox = Toolbox(
        store=store,
        run_id="RUN-1",
        case_id="CASE-1",
        brief=brief,
        budget_id="BUD-1",
        admitted=[],
        candidates=[],
        variables=[],
        sources_by_id={},
    )
    return settings, store, brief, toolbox


def test_structured_output_repairs_once(tmp_path):
    settings, store, brief, toolbox = _setup(tmp_path)
    researcher = DeepSeekResearcher(settings, store, "RUN-1", "BUD-1", toolbox)
    fake = FakeAgent(["这不是 JSON", json.dumps(VALID_BATCH, ensure_ascii=False)])
    with patch("langchain.agents.create_agent", return_value=fake):
        outcome = researcher.run([TASKS["T-FACTS"]], toolbox)
    assert fake.calls == 2
    assert outcome.batches[0].claims[0].text == "公司销量 100 万件"
    assert outcome.diagnostics == []
    usage = store.usage_summary("RUN-1")
    assert usage["total_model_calls"] == 2


def test_structured_output_failure_saves_diagnostics(tmp_path):
    settings, store, brief, toolbox = _setup(tmp_path)
    researcher = DeepSeekResearcher(settings, store, "RUN-1", "BUD-1", toolbox)
    fake = FakeAgent(["bad", "still bad"])
    with patch("langchain.agents.create_agent", return_value=fake):
        outcome = researcher.run([TASKS["T-FACTS"]], toolbox)
    assert fake.calls == 2
    assert outcome.diagnostics and outcome.diagnostics[0]["error"] == "structured_output_failed"
    assert outcome.batches[0].gaps[0].kind == "service_limited"
    assert "结构化输出连续两次失败" in outcome.batches[0].gaps[0].description


def test_budget_exhausted_ends_finitely(tmp_path):
    settings, store, brief, toolbox = _setup(tmp_path, max_model=1)
    researcher = DeepSeekResearcher(settings, store, "RUN-1", "BUD-1", toolbox)
    fake = FakeAgent(["bad", json.dumps(VALID_BATCH, ensure_ascii=False)])
    with patch("langchain.agents.create_agent", return_value=fake):
        outcome = researcher.run([TASKS["T-FACTS"], TASKS["T-THESIS"]], toolbox)
    # 第一次模型调用后预算用尽，修复调用无法预留 → 有限结束，不继续下一个任务
    assert fake.calls == 1
    assert any("budget_exceeded" in d.get("error", "") for d in outcome.diagnostics)
    assert len(outcome.batches) == 1
    assert store.usage_summary("RUN-1")["total_model_calls"] == 1
    assert not store.reserve_budget("BUD-1", "model", 1)


def test_parse_batch_handles_code_fence_and_malformed():
    fenced = "```json\n" + json.dumps(VALID_BATCH, ensure_ascii=False) + "\n```"
    parsed = DeepSeekResearcher._parse_batch(fenced, "T-FACTS")
    assert parsed is not None and parsed.task_id == "T-FACTS"
    assert DeepSeekResearcher._parse_batch("完全不是 JSON", "T-FACTS") is None
    parsed, reason = DeepSeekResearcher._parse_batch_detailed('{"task_id":', "T-FACTS")
    assert parsed is None and reason and reason == "json_object_missing_or_truncated"
    # 必填字段缺失仍视为结构化输出失败
    assert DeepSeekResearcher._parse_batch('{"task_id": "T-FACTS", "claims": [{"claim_type": "disclosed_fact"}]}', "T-FACTS") is None
    assert DeepSeekResearcher._parse_batch('{"task_id": "T-FACTS", "gaps": [{"kind": "identity"}]}', "T-FACTS") is None


def test_partial_json_recovery_keeps_only_complete_items():
    raw = '{"task_id":"T-FACTS","claims":[' + json.dumps(VALID_BATCH["claims"][0], ensure_ascii=False) + ',{"text":"unfinished'
    batch = DeepSeekResearcher._recover_truncated_batch(raw, "T-FACTS")
    assert batch is not None
    assert len(batch.claims) == 1
    assert batch.claims[0].text == "公司销量 100 万件"


def test_task_output_contracts_reduce_redundant_arrays():
    assert "claims、candidate_variables、counter_evidence 必须为空" in DeepSeekResearcher._coverage_contract("T-THESIS")
    assert "最多 8 条关键 claims" in DeepSeekResearcher._coverage_contract("T-FINANCIALS")


def test_task_bounds_preserve_priority_results_and_report_overflow():
    batch = DeepSeekResearcher._parse_batch(json.dumps({
        "task_id": "T-THESIS",
        "claims": [{"text": "重复事实", "support_evidence_ids": ["E1"]}],
        "hypotheses": [{"statement": f"假设{i}", "support_evidence_ids": ["E1"]} for i in range(8)],
    }, ensure_ascii=False), "T-THESIS")
    bounded = DeepSeekResearcher._bound_batch("T-THESIS", batch)
    assert bounded.claims == []
    assert len(bounded.hypotheses) == 6
    assert any("超出本任务" in gap.description for gap in bounded.gaps)


def test_direct_acceptance_is_task_specific_and_preserves_valid_evidence_gaps():
    gap_only = DeepSeekResearcher._parse_batch(json.dumps({
        "task_id": "T-FINANCIALS",
        "gaps": [{"kind": "evidence_missing", "description": "缺少同口径数据"}],
    }, ensure_ascii=False), "T-FINANCIALS")
    assert gap_only is not None
    assert DeepSeekResearcher._direct_batch_issue("T-FINANCIALS", gap_only, {"E1"}) is None

    wrong_task_content = DeepSeekResearcher._parse_batch(json.dumps({
        "task_id": "T-THESIS",
        "claims": [{"text": "多余事实", "support_evidence_ids": ["E1"]}],
    }, ensure_ascii=False), "T-THESIS")
    assert wrong_task_content is not None
    bounded = DeepSeekResearcher._bound_batch("T-THESIS", wrong_task_content)
    assert bounded.claims == []
    assert DeepSeekResearcher._direct_batch_issue("T-THESIS", bounded, {"E1"}) == "missing_task_output_after_bound"

    unknown_counter = DeepSeekResearcher._parse_batch(json.dumps({
        "task_id": "T-RISK",
        "counter_evidence": [{"query": "反证检索", "result": "找到一项", "evidence_ids": ["E404"]}],
    }, ensure_ascii=False), "T-RISK")
    assert unknown_counter is not None
    assert DeepSeekResearcher._direct_batch_issue("T-RISK", unknown_counter, {"E1"}) == "unsupported_evidence_ids:E404"


def test_run_recovers_verified_items_when_provider_hits_output_ceiling(tmp_path):
    settings, store, brief, toolbox = _setup(tmp_path)
    brief.mode = "coverage"
    researcher = DeepSeekResearcher(settings, store, "RUN-1", "BUD-1", toolbox)
    complete = json.dumps(VALID_BATCH["claims"][0], ensure_ascii=False)
    raw = '{"task_id":"T-FACTS","claims":[' + complete + ',{"text":"unfinished'
    response = AIMessage(
        content=raw,
        response_metadata={"finish_reason": "length"},
        usage_metadata={"input_tokens": 500, "output_tokens": 8192, "total_tokens": 8692},
    )

    class BoundModel:
        def invoke(self, messages):
            return response

    with (
        patch.object(toolbox, "coverage_packet", return_value=("verified packet", {"E1"})),
        patch.object(type(researcher.model), "bind", return_value=BoundModel()),
    ):
        outcome = researcher.run([TASKS["T-FACTS"]], toolbox)

    assert len(outcome.batches[0].claims) == 1
    assert outcome.batches[0].gaps[0].kind == "service_limited"
    assert any(d.get("warning") == "partial_output_recovered" for d in outcome.diagnostics)
    assert store.get_scratch("RUN-1", "task_result:T-FACTS")["status"] == "succeeded"


def test_parse_batch_normalizes_model_draft_forms():
    """真实模型草稿的容错：额外键、自造缺口类别、带说明的假设、字符串数字。"""
    payload = {
        "task_id": "T-FACTS",
        "unknown_top": "drop me",
        "claims": [
            {"text": "销量 100 万件", "claim_type": "disclosed_fact", "support_evidence_ids": ["E1"], "extra": 1},
            {"text": "推测", "claim_type": "weird_type", "support_evidence_ids": []},
        ],
        "hypotheses": [
            {"statement": "提价 5% 达标", "assumed_values": ["price_change=0.05（用户假设）"], "key_variables": ["price_change"]},
            {"statement": "另一种写法", "assumed_values": {"price_change": "+5%（说明）", "volume_units": 100, "note": "x"}},
        ],
        "candidate_variables": [
            {"variable_key": "volume_units", "value": "100", "unit": "万件", "period": "2025", "value_type": "actual", "source_evidence_id": "E1", "label": "销量", "junk": 1},
            {"variable_key": "fixed_cost_cny", "value": "200万元", "unit": "万元", "source_evidence_id": "E4"},
            {"variable_key": "base_price_cny_per_unit", "value": 10.5, "unit": "元/件", "value_type": "forecast", "source_evidence_id": "E2"},
        ],
        "gaps": [
            {"kind": "identity", "description": "缺公司名称原文", "material_to_conclusion": "true", "evidence_ids": ["E1"]},
            {"kind": "input_missing", "description": "缺固定成本", "material_to_conclusion": "否"},
        ],
        "next_checks": [{"event": "下一期报告", "timing": "2026Q1"}],
    }
    batch = DeepSeekResearcher._parse_batch(json.dumps(payload, ensure_ascii=False), "T-FACTS")
    assert batch is not None
    assert [c.claim_type for c in batch.claims] == ["disclosed_fact", "inferred"]
    from decimal import Decimal

    assert batch.hypotheses[0].assumed_values == {"price_change": Decimal("0.05")}
    assert batch.hypotheses[1].assumed_values == {"price_change": Decimal("0.05"), "volume_units": Decimal("100")}
    # 带单位的 value 被丢弃，不臆测数值
    assert [v.variable_key for v in batch.candidate_variables] == ["volume_units", "base_price_cny_per_unit"]
    assert batch.candidate_variables[0].value == Decimal("100")
    assert batch.candidate_variables[1].value == Decimal("10.5")
    assert batch.candidate_variables[1].value_type == "forecast"
    assert [g.kind for g in batch.gaps] == ["evidence_missing", "input_missing"]
    assert [g.material_to_conclusion for g in batch.gaps] == [True, False]
    assert batch.next_checks[0].event == "下一期报告"


def test_researcher_factory_and_service_limit(tmp_path):
    demo_brief = Brief(
        brief_id="B", mode="verify", subject=Subject(market="DEMO", ticker="DEMO01", name="甲公司"),
        as_of=datetime(2026, 12, 18, tzinfo=TZ), question="q",
    )
    real_brief = demo_brief.model_copy(update={"subject": Subject(market="CN", ticker="600000", name="浦发银行")})
    no_key = Settings(llm_provider="none", deepseek_api_key="", data_dir=tmp_path)
    researcher, reason = create_researcher(no_key, real_brief)
    assert researcher is None and "未配置模型密钥" in reason
    researcher, reason = create_researcher(no_key, demo_brief)
    assert isinstance(researcher, DemoResearcher) and reason is None
    with_key = Settings(llm_provider="deepseek", deepseek_api_key="sk-test", data_dir=tmp_path)
    researcher, reason = create_researcher(with_key, real_brief)
    assert researcher is DeepSeekResearcher and reason is None
    # DEMO 演示公司始终走确定性离线演示研究员，即使配置了真实模型密钥
    researcher, reason = create_researcher(with_key, demo_brief)
    assert isinstance(researcher, DemoResearcher) and reason is None


def test_coverage_rejects_empty_wrong_task_and_unknown_evidence(tmp_path):
    settings, store, brief, toolbox = _setup(tmp_path)
    brief.mode = "coverage"
    researcher = DeepSeekResearcher(settings, store, "RUN-1", "BUD-1", toolbox)
    assert researcher._parse_batch('{"task_id":"T-FACTS","result":"ok"}', "T-FACTS") is None
    assert researcher._parse_batch(json.dumps(VALID_BATCH), "T-RISK") is None
    replies = [AIMessage(content="{}"), AIMessage(content=json.dumps(VALID_BATCH))]
    with patch.object(type(researcher.model), "invoke", side_effect=replies) as invoke:
        result = researcher.run([TASKS["T-FACTS"]], toolbox)
    assert invoke.call_count == 2
    assert invoke.call_args.args[0][0].type == "system"
    assert result.diagnostics[0]["error"] == "structured_output_failed"
    assert store.get_scratch("RUN-1", "task_result:T-FACTS")["status"] == "failed"


def test_coverage_repair_uses_original_evidence(tmp_path):
    settings, store, brief, toolbox = _setup(tmp_path)
    brief.mode = "coverage"
    researcher = DeepSeekResearcher(settings, store, "RUN-1", "BUD-1", toolbox)
    replies = [AIMessage(content="{}"), AIMessage(content=json.dumps(VALID_BATCH))]
    with patch.object(toolbox, "coverage_packet", return_value=("销量 100 万件", {"E1"})), \
            patch.object(type(researcher.model), "invoke", side_effect=replies):
        result = researcher.run([TASKS["T-FACTS"]], toolbox)
    assert result.model_calls == 2 and not result.diagnostics
    assert store.get_scratch("RUN-1", "task_result:T-FACTS")["status"] == "succeeded"
