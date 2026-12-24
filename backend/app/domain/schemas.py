"""数据契约：外部输入与内部记录的统一 Pydantic 模型。

约束：
- 内部数值一律 Decimal，交换时小数序列化为十进制字符串。
- 百分数以比例存储（0.10 表示 10%）。
- 空值用 None，并附原因字段。
- 所有记录带稳定 ID，版本间沿用同一业务标识并保存 revision。
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = "1.0"
RULE_VERSION = "v2.0"
SKILL_VERSION = "v2.0"

Mode = Literal["verify", "coverage", "refresh"]
Chapter = Literal["company", "thesis", "financials", "risks", "conclusion"]
Depth = Literal["standard", "deep"]
ResearchStatus = Literal["complete", "partial", "insufficient"]
RunStatus = Literal["queued", "running", "succeeded", "failed"]
AuditStatus = Literal["not_run", "blocked", "passed"]

CHAPTER_ORDER: list[str] = ["company", "thesis", "financials", "risks", "conclusion"]
CHAPTER_TITLES = {
    "company": "公司与业务",
    "thesis": "投资逻辑与驱动链",
    "financials": "财务与估值",
    "risks": "风险与反证",
    "conclusion": "结论与核验计划",
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Subject(StrictModel):
    market: str
    ticker: str
    name: str

    @field_validator("market")
    @classmethod
    def _upper_market(cls, v: str) -> str:
        return v.strip().upper()


class Changes(StrictModel):
    assumptions: dict[str, Decimal] = Field(default_factory=dict)
    add_material_ids: list[str] = Field(default_factory=list)
    exclude_source_ids: list[str] = Field(default_factory=list)
    as_of: datetime | None = None
    rewrite_block_id: str | None = None


class ReportRef(StrictModel):
    case_id: str
    version_id: str


class RunRequest(StrictModel):
    reference_report: ReportRef | None = None
    mode: Mode
    subject: Subject | None = None
    case_id: str | None = None
    parent_version_id: str | None = None
    as_of: datetime | None = None
    question: str | None = None
    material_ids: list[str] = Field(default_factory=list)
    depth: Depth = "standard"
    chapters: list[Chapter] = Field(default_factory=list)
    collect_only: bool = False
    assumptions: dict[str, Decimal] = Field(default_factory=dict)
    quant_requested: bool = False
    changes: Changes | None = None


# ---------------------------------------------------------------------------
# 研究记录对象
# ---------------------------------------------------------------------------


class Brief(StrictModel):
    brief_id: str
    mode: Mode
    subject: Subject
    as_of: datetime
    market_timezone: str = "Asia/Shanghai"
    target_period: str | None = None
    question: str = ""
    scope: str = ""
    depth: Depth = "standard"
    chapters: list[str] = Field(default_factory=list)
    collect_only: bool = False
    budget_id: str = ""
    rule_version: str = RULE_VERSION
    skill_version: str = SKILL_VERSION
    assumptions: dict[str, Decimal] = Field(default_factory=dict)
    material_ids: list[str] = Field(default_factory=list)
    exclude_source_ids: list[str] = Field(default_factory=list)
    quant_requested: bool = False
    changed_keys: list[str] = Field(default_factory=list)
    required_task_ids: list[str] = Field(default_factory=list)
    parent_version_id: str | None = None
    rewrite_block_id: str | None = None


class Source(StrictModel):
    source_id: str
    publisher: str
    origin_id: str
    title: str = ""
    doc_type: str = "announcement"
    doc_version: str = "v1"
    disclosed_at: datetime | None = None
    first_public_at: datetime | None = None
    retrieved_at: datetime | None = None
    revised_at: datetime | None = None
    file_fingerprint: str | None = None
    url: str | None = None
    simulated: bool = False
    material_id: str | None = None
    text_body: str | None = None


class Locator(StrictModel):
    locator_type: Literal["pdf_page", "table_cell", "api_field", "text_span", "fixture_record"]
    page: int | None = None
    table: str | None = None
    cell: str | None = None
    field: str | None = None
    record_key: str | None = None
    span: list[int] | None = None
    quote: str = ""


class Evidence(StrictModel):
    evidence_id: str
    source_id: str
    company: str
    quote: str
    locator: Locator
    available_at: datetime | None = None
    period: str | None = None
    metric: str | None = None
    unit: str | None = None
    revision: int = 1
    admission_status: Literal["admitted", "rejected", "pending"] = "pending"
    admission_reason: str = ""
    source_version_note: str = ""
    origin_id: str | None = None
    doc_type: str | None = None
    simulated: bool = False


class Claim(StrictModel):
    claim_id: str
    text: str
    claim_type: Literal["disclosed_fact", "relayed", "inferred"] = "disclosed_fact"
    support_evidence_ids: list[str] = Field(default_factory=list)
    oppose_evidence_ids: list[str] = Field(default_factory=list)
    verification_status: Literal["verified", "pending", "rejected", "disputed"] = "pending"
    dispute_reason: str | None = None
    task_id: str | None = None
    human_review: bool = False


class Variable(StrictModel):
    variable_key: str
    value: Decimal
    unit: str = ""
    currency: str = "CNY"
    segment: str | None = None
    period: str | None = None
    consolidation: str | None = None
    period_type: Literal["single_quarter", "cumulative", "annual", "point_in_time", "ttm"] = "annual"
    value_type: Literal["actual", "forecast", "assumption", "consensus"] = "actual"
    source_evidence_id: str | None = None
    calc_id: str | None = None
    revision: int = 1
    label: str = ""
    provenance: str = "evidence"  # evidence | assumption | calculation


class Hypothesis(StrictModel):
    hypothesis_id: str
    statement: str
    horizon: str = ""
    key_variables: list[str] = Field(default_factory=list)
    assumed_values: dict[str, Decimal] = Field(default_factory=dict)
    proposer: str = "researcher"
    claim_ids: list[str] = Field(default_factory=list)
    support_evidence_ids: list[str] = Field(default_factory=list)
    counter_evidence_ids: list[str] = Field(default_factory=list)
    invalidation_conditions: list[str] = Field(default_factory=list)
    next_check_event: str = ""
    status: Literal["active", "weakened", "falsified", "unverified"] = "active"


class CalcInput(StrictModel):
    key: str
    value: Decimal
    unit: str = ""
    revision: int = 1
    origin: Literal["evidence", "assumption", "calc", "constant"] = "evidence"
    ref_id: str | None = None


class Calculation(StrictModel):
    calc_id: str
    formula: str
    formula_version: str = "1.0"
    inputs: list[CalcInput] = Field(default_factory=list)
    output: Decimal | None = None
    unit: str = ""
    rounding: str = "display:2dp"
    missing_reason: str | None = None
    label: str = ""
    scenario: bool = False
    display: Literal["decimal", "percent", "money"] = "decimal"


class Review(StrictModel):
    issue_id: str
    rule_no: str
    object_id: str
    impact: Literal["info", "warn", "block"] = "warn"
    reason: str
    resolution: str = ""
    affected_blocks: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class Gap(StrictModel):
    gap_id: str
    kind: Literal["evidence_missing", "input_missing", "disclosure_absent", "source_excluded", "tool_failure", "service_limited", "chapter_unavailable"] = "evidence_missing"
    description: str
    material_to_conclusion: bool = True
    needed_material: str = ""
    affected: list[str] = Field(default_factory=list)


class NextCheck(StrictModel):
    check_id: str
    event: str
    timing: str = ""
    linked_hypothesis_id: str | None = None
    why: str = ""


class Block(StrictModel):
    block_id: str
    kind: str
    title: str = ""
    text_template: str
    claim_ids: list[str] = Field(default_factory=list)
    variable_keys: list[str] = Field(default_factory=list)
    calc_ids: list[str] = Field(default_factory=list)
    hypothesis_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    chapter: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class RiskItem(StrictModel):
    risk_id: str
    horizon: Literal["short", "medium"] = "short"
    description: str
    hypothesis_id: str | None = None
    threshold_key: str | None = None
    threshold_value: Decimal | None = None
    impact_path: str = ""
    verify_event: str = ""
    opposite_evidence_ids: list[str] = Field(default_factory=list)


class Snapshot(StrictModel):
    schema_version: str = SCHEMA_VERSION
    version_id: str
    case_id: str
    parent_version_id: str | None = None
    mode: Mode = "verify"
    created_at: datetime
    as_of: datetime
    subject: Subject
    question: str
    depth: Depth = "standard"
    chapters: list[str] = Field(default_factory=list)
    collect_only: bool = False
    evidence_set_id: str
    evidence: list[Evidence] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    variables: list[Variable] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    reviews: list[Review] = Field(default_factory=list)
    risks: list[RiskItem] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)
    gaps: list[Gap] = Field(default_factory=list)
    next_checks: list[NextCheck] = Field(default_factory=list)
    citation_map: dict[str, str] = Field(default_factory=dict)
    record_revisions: dict[str, int] = Field(default_factory=dict)
    rule_version: str = RULE_VERSION
    skill_version: str = SKILL_VERSION
    model_config_id: str = "offline-demo"
    check_status: str = "not_run"
    check_details: list[dict[str, Any]] = Field(default_factory=list)
    change_summary: list[dict[str, Any]] = Field(default_factory=list)
    research_status: ResearchStatus = "partial"
    audit_status: AuditStatus = "not_run"
    audit_details: list[dict[str, Any]] = Field(default_factory=list)
    assumptions: dict[str, Decimal] = Field(default_factory=dict)
    quant: dict[str, Any] | None = None
    usage: dict[str, Any] = Field(default_factory=dict)
    counter_queries: list[dict[str, Any]] = Field(default_factory=list)
    rewritten_block_ids: list[str] = Field(default_factory=list)
    exclusion_notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 研究员结构化输出（FindingBatch）
# ---------------------------------------------------------------------------


class ClaimDraft(StrictModel):
    text: str
    claim_type: Literal["disclosed_fact", "relayed", "inferred"] = "disclosed_fact"
    support_evidence_ids: list[str] = Field(default_factory=list)
    oppose_evidence_ids: list[str] = Field(default_factory=list)
    dispute_reason: str | None = None


class HypothesisDraft(StrictModel):
    statement: str
    horizon: str = ""
    key_variables: list[str] = Field(default_factory=list)
    assumed_values: dict[str, Decimal] = Field(default_factory=dict)
    claim_ids: list[str] = Field(default_factory=list)
    support_evidence_ids: list[str] = Field(default_factory=list)
    counter_evidence_ids: list[str] = Field(default_factory=list)
    invalidation_conditions: list[str] = Field(default_factory=list)
    next_check_event: str = ""


class VariableDraft(StrictModel):
    currency: str = "CNY"
    segment: str | None = None
    consolidation: str | None = None
    variable_key: str
    value: Decimal
    unit: str = ""
    period: str | None = None
    period_type: Literal["single_quarter", "cumulative", "annual", "point_in_time", "ttm"] = "annual"
    value_type: Literal["actual", "forecast", "assumption", "consensus"] = "actual"
    source_evidence_id: str | None = None
    label: str = ""


class GapDraft(StrictModel):
    kind: Literal["evidence_missing", "input_missing", "disclosure_absent", "source_excluded", "tool_failure", "service_limited", "chapter_unavailable"] = "evidence_missing"
    description: str
    material_to_conclusion: bool = True
    needed_material: str = ""
    affected: list[str] = Field(default_factory=list)


class NextCheckDraft(StrictModel):
    event: str
    timing: str = ""
    why: str = ""


class CounterEvidenceDraft(StrictModel):
    query: str
    result: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    unavailable_reason: str | None = None


class FindingBatch(StrictModel):
    task_id: str
    claims: list[ClaimDraft] = Field(default_factory=list)
    hypotheses: list[HypothesisDraft] = Field(default_factory=list)
    candidate_variables: list[VariableDraft] = Field(default_factory=list)
    counter_evidence: list[CounterEvidenceDraft] = Field(default_factory=list)
    gaps: list[GapDraft] = Field(default_factory=list)
    next_checks: list[NextCheckDraft] = Field(default_factory=list)


class FindingsRecord(StrictModel):
    findings_id: str
    run_id: str
    evidence_set_id: str
    batches: list[FindingBatch] = Field(default_factory=list)
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)
    counter_queries: list[CounterEvidenceDraft] = Field(default_factory=list)
