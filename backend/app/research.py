"""研究员工厂、受约束工具与结构化发现（FindingBatch）。

- 研究员通过工具读取受约束的只读视图：search_sources / read_evidence / lookup_financials / read_method。
- 模型提交 FindingBatch，由 Pydantic 验证类型，程序再检查 ID 是否真实存在、原文能否支持结论。
- 离线演示模式（market=DEMO 且未配置模型密钥）使用确定性研究员，直接走同一业务图并明确标识。
- 真实公司未配置模型密钥时返回服务限制，不编造结论。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .domain.admission import quote_supports_claim, verify_claims
from .domain.finance import display_percent
from .domain.schemas import (
    ClaimDraft,
    CounterEvidenceDraft,
    Evidence,
    FindingBatch,
    FindingsRecord,
    GapDraft,
    HypothesisDraft,
    NextCheckDraft,
    Source,
    Variable,
    VariableDraft,
)
from .skills import load_card, select_main_card

METRIC_TO_VARIABLE = {
    "volume": "volume_units",
    "price": "base_price_cny_per_unit",
    "unit_variable_cost": "unit_variable_cost_cny",
    "fixed_cost": "fixed_cost_cny",
    "total_revenue": "total_revenue_cny",
    "segment_revenue": "cloth_revenue_cny",
}

COUNTER_QUERIES = [
    "长协 锁价 折扣 结算周期",
    "库存 原料 成本",
    "客户流失 新增供给 产能",
    "实际成交价 未披露",
]


class BudgetExceeded(Exception):
    pass


class ServiceLimited(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class StructuredOutputError(Exception):
    def __init__(self, message: str, diagnostics: dict[str, Any] | None = None):
        super().__init__(message)
        self.diagnostics = diagnostics or {}


@dataclass
class ResearchOutcome:
    batches: list[FindingBatch] = field(default_factory=list)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    counter_queries: list[CounterEvidenceDraft] = field(default_factory=list)
    researcher_kind: str = "demo"
    service_limited_reason: str | None = None
    model_calls: int = 0


# ---------------------------------------------------------------------------
# 受约束工具
# ---------------------------------------------------------------------------


def data_records_to_domain(records: list[Any], brief: Any) -> tuple[list[Source], list[Evidence], list[Variable]]:
    """标准化数据记录 → Source/Evidence/Variable（只做转换，不做准入与落库）。

    collect 阶段预取与 investigate 阶段工具取数共用同一转换，保证口径一致。
    """
    from decimal import Decimal

    from .domain.schemas import Locator

    groups: dict[str, list[Any]] = {}
    for r in records:
        if r.dataset.startswith("financial"):
            key = f"{r.dataset}|{r.period}"
        else:
            # 缺披露日期的公告单独成组，避免同来源其他公告的日期使其误过准入
            key = "announcement|known" if r.disclosed_at is not None else "announcement|unknown"
        groups.setdefault(key, []).append(r)

    sources: dict[str, Source] = {}
    evidences: list[Evidence] = []
    variables: list[Variable] = []
    for items in groups.values():
        first = items[0]
        is_fin = first.dataset.startswith("financial")
        statement = first.locator.get("table", "")
        if is_fin:
            source_id = f"SRC-AK-{first.dataset}-{first.symbol}-{first.period}"
            title = f"{brief.subject.name} {first.period} {statement}（东方财富）"
            publisher = "东方财富（经 akshare 获取）"
            doc_type = "financial_statement"
        else:
            source_id = f"SRC-AK-ANN-{first.symbol}" + ("" if first.disclosed_at is not None else "-UNKNOWN")
            title = f"{brief.subject.name} 公告列表（巨潮资讯）"
            publisher = "巨潮资讯（经 akshare 获取）"
            doc_type = "announcement"
        disclosed_values = [r.disclosed_at for r in items if r.disclosed_at is not None]
        disclosed = min(disclosed_values) if disclosed_values else None
        sources[source_id] = Source(
            source_id=source_id,
            publisher=publisher,
            origin_id=source_id,
            title=title,
            doc_type=doc_type,
            doc_version="v1",
            disclosed_at=disclosed,
            first_public_at=disclosed,
            retrieved_at=first.fetched_at,
            url=first.url,
            simulated=False,
        )
        statement_code = {"financial_income": "I", "financial_balance": "B", "financial_cash": "C"}.get(first.dataset, "F")
        for seq, r in enumerate(items, start=1):
            period_key = (r.period or "UNKNOWN").replace("-", "")
            if is_fin:
                eid = f"EVD-AK-{r.symbol}-{period_key}-{statement_code}{seq:02d}"
            else:
                suffix = (r.raw_hash or r.record_id.removeprefix("AK-"))[:6].upper()
                eid = f"EVD-AK-{r.symbol}-ANN-{period_key}-{suffix}"
            evidences.append(
                Evidence(
                    evidence_id=eid,
                    source_id=source_id,
                    company=brief.subject.ticker,
                    quote=r.text,
                    locator=Locator(
                        locator_type="api_field",
                        table=r.locator.get("table"),
                        field=r.metric or r.label,
                        record_key=r.record_id,
                        quote=r.text,
                    ),
                    available_at=r.available_at,
                    period=r.period,
                    metric=r.metric,
                    unit=r.unit or None,
                    revision=r.revision,
                    source_version_note=r.time_assumption or "",
                )
            )
            if r.variable_key and r.value is not None:
                period = r.period or ""
                variables.append(
                    Variable(
                        variable_key=r.variable_key,
                        value=Decimal(r.value),
                        unit=r.unit,
                        currency="CNY",
                        period=period or None,
                        period_type="annual" if period.endswith("12-31") else "cumulative",
                        value_type="actual",
                        source_evidence_id=eid,
                        revision=r.revision,
                        label=r.label,
                    )
                )
    return list(sources.values()), evidences, variables


class Toolbox:
    """研究员可用的只读工具集合。所有访问都经过授权快照与预算。"""

    def __init__(
        self,
        store: Any,
        run_id: str,
        case_id: str,
        brief: Any,
        budget_id: str,
        admitted: list[Evidence],
        candidates: list[Evidence],
        variables: list[Variable],
        sources_by_id: dict[str, Source],
        search_fail: bool = False,
        data_service: Any = None,
    ):
        self.store = store
        self.run_id = run_id
        self.case_id = case_id
        self.brief = brief
        self.budget_id = budget_id
        self.admitted = {e.evidence_id: e for e in admitted}
        self.rejected = {e.evidence_id: e for e in candidates if e.admission_status == "rejected"}
        self.candidates = candidates
        self.variables = variables
        self.sources_by_id = sources_by_id
        self.search_fail = search_fail
        self.data_service = data_service
        self.search_log: list[dict[str, Any]] = []
        self._search_cache: dict[str, dict[str, Any]] = {}
        self._fetch_cache: dict[tuple[str, int], dict[str, Any]] = {}

    # -- search_sources -----------------------------------------------------
    def search_sources(self, query: str) -> dict[str, Any]:
        if query in self._search_cache:
            # 重复检索命中缓存，仍记录一次调用痕迹但不重复消耗预算
            return self._search_cache[query]
        if not self.store.reserve_budget(self.budget_id, "retrieval", 1):
            raise BudgetExceeded("检索预算已用尽")
        self.store.log_usage(self.run_id, "investigate", "retrieval", input_fingerprint=query, amount=1, status="ok")
        if self.search_fail:
            self.store.log_usage(self.run_id, "investigate", "retrieval", input_fingerprint=query, amount=1, status="timeout")
            raise TimeoutError("search_sources 超时（模拟工具超时）")
        tokens = [t for t in re.split(r"[\s,，、;；]+", query.strip()) if t]
        hits: list[dict[str, Any]] = []
        for ev in self.candidates:
            haystack = " ".join(filter(None, [ev.quote, ev.metric or "", ev.period or "", self.sources_by_id.get(ev.source_id).title if self.sources_by_id.get(ev.source_id) else ""]))
            if any(tok in haystack for tok in tokens):
                hits.append(
                    {
                        "evidence_id": ev.evidence_id,
                        "source_id": ev.source_id,
                        "quote": ev.quote[:160],
                        "metric": ev.metric,
                        "status": ev.admission_status,
                        "note": "仅返回已准入证据可作为事实引用" if ev.admission_status != "admitted" else "",
                    }
                )
        result = {"query": query, "hits": hits[:8], "total": len(hits), "note": "未检索到结果不等于不存在，需在缺口与核验计划中说明"}
        self._search_cache[query] = result
        self.search_log.append({"query": query, "hits": len(hits)})
        return result

    # -- read_evidence ------------------------------------------------------
    def read_evidence(self, evidence_id: str) -> dict[str, Any]:
        ev = self.admitted.get(evidence_id)
        if ev is None:
            return {"error": f"证据 {evidence_id} 不在本次授权准入快照中"}
        return ev.model_dump(mode="json")

    # -- lookup_financials --------------------------------------------------
    def lookup_financials(self, metric: str, period: str | None = None) -> dict[str, Any]:
        key = METRIC_TO_VARIABLE.get(metric, metric)
        found = []
        for var in self.variables:
            if var.variable_key != key:
                continue
            if period and var.period and var.period != period:
                continue
            if var.source_evidence_id and var.source_evidence_id not in self.admitted:
                continue
            found.append(
                {
                    "variable_key": var.variable_key,
                    "value": str(var.value),
                    "unit": var.unit,
                    "period": var.period,
                    "period_type": var.period_type,
                    "value_type": var.value_type,
                    "source_evidence_id": var.source_evidence_id,
                }
            )
        if not found:
            return {"found": False, "metric": metric, "reason": "未找到该指标的可定位记录（未披露或未查到）"}
        return {"found": True, "metric": metric, "records": found}

    # -- read_method --------------------------------------------------------
    def read_method(self, skill_id: str) -> dict[str, Any]:
        try:
            card = load_card(skill_id)
            return card.to_dict()
        except FileNotFoundError:
            return {"error": f"方法卡 {skill_id} 不存在"}

    # -- 真实数据源：财务三表与公告（tool sets，共用准入门禁） -----------------
    def _reserve_retrieval(self, fingerprint: str) -> None:
        if not self.store.reserve_budget(self.budget_id, "retrieval", 1):
            raise BudgetExceeded("检索预算已用尽")
        self.store.log_usage(self.run_id, "investigate", "retrieval", input_fingerprint=fingerprint, amount=1, status="ok")

    def _ingest_records(self, records: list[Any]) -> dict[str, Any]:
        """把标准化数据记录转为 source/evidence/variable，走与上传材料相同的准入门禁。

        已准入的证据直接并入本次授权快照，可在论断中引用；未准入的写入 rejected 并说明原因。
        """
        from .domain.admission import AdmissionContext, admit_evidence

        sources_list, evidences, variables = data_records_to_domain(records, self.brief)
        new_sources = {s.source_id: s for s in sources_list}
        record_evidence = {ev.locator.record_key: ev.evidence_id for ev in evidences if ev.locator.record_key}

        ctx = AdmissionContext(subject=self.brief.subject, as_of=self.brief.as_of)
        outcome = admit_evidence(evidences, new_sources, ctx)
        for src in new_sources.values():
            self.store.upsert_source(self.case_id, src.model_dump(mode="json"))
            self.sources_by_id[src.source_id] = src
        admitted_ids: list[str] = []
        for ev in outcome.admitted:
            self.store.upsert_evidence(self.case_id, self.run_id, ev.model_dump(mode="json"))
            if ev.evidence_id not in self.admitted:
                self.candidates.append(ev)
            self.admitted[ev.evidence_id] = ev
            admitted_ids.append(ev.evidence_id)
        for ev in outcome.rejected:
            self.store.upsert_evidence(self.case_id, self.run_id, ev.model_dump(mode="json"))
            self.rejected[ev.evidence_id] = ev
        existing_vars = {(v.variable_key, v.period, v.source_evidence_id) for v in self.variables}
        self.variables.extend(
            v for v in variables if (v.variable_key, v.period, v.source_evidence_id) not in existing_vars
        )
        return {
            "records": len(records),
            "admitted": len(admitted_ids),
            "rejected": len(outcome.rejected),
            "rejected_reasons": sorted({ev.admission_reason for ev in outcome.rejected})[:5],
            "items": [
                {
                    "evidence_id": record_evidence[r.record_id],
                    "period": r.period,
                    "label": r.label,
                    "value": r.value,
                    "unit": r.unit,
                    "variable_key": r.variable_key,
                    "available_at": r.available_at.isoformat(),
                    "text": r.text,
                    "url": r.url,
                }
                for r in records
                if record_evidence.get(r.record_id) in self.admitted
            ][:80],
        }

    def fetch_financials(self, periods: int = 4) -> dict[str, Any]:
        """从真实数据源获取公司财务三表（东财，经 akshare），自动准入后可引用。"""
        if self.brief.subject.market == "DEMO":
            return {"error": "DEMO 演示公司不使用真实数据源"}
        if self.data_service is None:
            return {"error": "数据服务未配置"}
        cache_key = ("financials", periods)
        if cache_key in self._fetch_cache:
            return self._fetch_cache[cache_key]
        self._reserve_retrieval(f"financials:{self.brief.subject.ticker}:{periods}")
        try:
            records = self.data_service.financials(self.brief.subject.ticker, periods=periods)
        except Exception as exc:
            result = {"error": f"真实财务数据获取失败：{exc}", "admitted": 0}
            self._fetch_cache[cache_key] = result
            return result
        result = self._ingest_records(records)
        result["kind"] = "financials"
        self._fetch_cache[cache_key] = result
        return result

    def fetch_announcements(self, days: int = 90) -> dict[str, Any]:
        """从巨潮资讯获取个股公告题录（含公告日期与原文链接），自动准入后可引用。"""
        if self.brief.subject.market == "DEMO":
            return {"error": "DEMO 演示公司不使用真实数据源"}
        if self.data_service is None:
            return {"error": "数据服务未配置"}
        cache_key = ("announcements", days)
        if cache_key in self._fetch_cache:
            return self._fetch_cache[cache_key]
        self._reserve_retrieval(f"announcements:{self.brief.subject.ticker}:{days}")
        try:
            records = self.data_service.announcements(self.brief.subject.ticker, days=days)
        except Exception as exc:
            result = {"error": f"公告获取失败：{exc}", "admitted": 0}
            self._fetch_cache[cache_key] = result
            return result
        if not records:
            result = {"kind": "announcement", "records": 0, "admitted": 0, "items": [], "note": "该区间未取到公告（未查到，不等于不存在）"}
            self._fetch_cache[cache_key] = result
            return result
        result = self._ingest_records(records)
        result["kind"] = "announcement"
        self._fetch_cache[cache_key] = result
        return result


# ---------------------------------------------------------------------------
# 离线演示研究员（确定性，仅 market=DEMO）
# ---------------------------------------------------------------------------


class DemoResearcher:
    """明确标识的离线演示模式：不调用任何模型，用确定性规则调用同一组受约束工具。"""

    kind = "demo-offline"

    def run(self, tasks: list[Any], toolbox: Toolbox) -> ResearchOutcome:
        outcome = ResearchOutcome(researcher_kind=self.kind)
        for task in tasks:
            try:
                batch = getattr(self, f"_task_{task.task_id.lower().replace('-', '_')}")(task, toolbox)
            except Exception as exc:  # 工具异常转为诊断，不伪装成“没有反证”
                outcome.diagnostics.append({"task_id": task.task_id, "error": str(exc)})
                batch = FindingBatch(
                    task_id=task.task_id,
                    gaps=[
                        GapDraft(
                            kind="tool_failure",
                            description=f"任务 {task.task_id} 执行失败：{exc}",
                            material_to_conclusion=False,
                            needed_material="重试该任务或补充可用来源",
                            affected=[task.task_id],
                        )
                    ],
                )
            outcome.batches.append(batch)
            outcome.counter_queries.extend(batch.counter_evidence)
        return outcome

    # -- helpers ------------------------------------------------------------
    def _claims_from_admitted(self, toolbox: Toolbox) -> tuple[list[ClaimDraft], list[VariableDraft], list[GapDraft]]:
        claims: list[ClaimDraft] = []
        variables: list[VariableDraft] = []
        gaps: list[GapDraft] = []
        for ev in toolbox.admitted.values():
            text = ev.quote.rstrip("。")
            claims.append(ClaimDraft(text=text, claim_type="disclosed_fact", support_evidence_ids=[ev.evidence_id]))
            if ev.metric == "disclosure_gap":
                gaps.append(
                    GapDraft(
                        kind="disclosure_absent",
                        description=ev.quote.rstrip("。"),
                        material_to_conclusion=True,
                        needed_material="公司定期报告中的销量、单位变动成本与固定成本披露",
                        affected=["T-SCENARIO", "T-FINANCIALS"],
                    )
                )
        for var in toolbox.variables:
            if var.source_evidence_id and var.source_evidence_id not in toolbox.admitted:
                continue
            if var.provenance != "evidence":
                continue
            variables.append(
                VariableDraft(
                    variable_key=var.variable_key,
                    value=var.value,
                    unit=var.unit,
                    period=var.period,
                    period_type=var.period_type,
                    value_type=var.value_type,
                    source_evidence_id=var.source_evidence_id,
                    label=var.label,
                )
            )
        return claims, variables, gaps

    def _has_var(self, toolbox: Toolbox, key: str) -> bool:
        return any(v.variable_key == key for v in toolbox.variables)

    # -- tasks --------------------------------------------------------------
    def _task_t_facts(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        claims, variables, gaps = self._claims_from_admitted(toolbox)
        # 缺少的基期变量显式列为缺口
        if self._has_var(toolbox, "total_revenue_cny") and self._has_var(toolbox, "cloth_revenue_cny"):
            if not all(self._has_var(toolbox, k) for k in ("unit_variable_cost_cny", "fixed_cost_cny", "volume_units")):
                if not any(g.description for g in gaps):
                    gaps.append(
                        GapDraft(
                            kind="input_missing",
                            description="缺少单位变动成本、固定成本与销量，无法计算利润情景",
                            material_to_conclusion=True,
                            needed_material="公司定期报告中的销量、单位变动成本与固定成本披露",
                            affected=["T-SCENARIO", "T-FINANCIALS"],
                        )
                    )
        return FindingBatch(task_id=task.task_id, claims=claims, candidate_variables=variables, gaps=gaps)

    def _task_t_business(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        claims: list[ClaimDraft] = []
        for ev in toolbox.admitted.values():
            if ev.metric in {"business_description", "capacity"}:
                claims.append(ClaimDraft(text=ev.quote.rstrip("。"), claim_type="disclosed_fact", support_evidence_ids=[ev.evidence_id]))
        gaps: list[GapDraft] = []
        if not claims:
            gaps.append(
                GapDraft(
                    kind="chapter_unavailable",
                    description="现有材料未包含产品、客户、盈利机制与竞争格局的可定位披露，公司与业务章节暂不能判断",
                    material_to_conclusion=True,
                    needed_material="公司年报业务概要、分部收入与客户披露",
                    affected=["T-BUSINESS"],
                )
            )
        return FindingBatch(task_id=task.task_id, claims=claims, gaps=gaps)

    def _task_t_thesis(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        brief = toolbox.brief
        assumptions = {k: Decimal(str(v)) for k, v in brief.assumptions.items()}
        has_price_assumption = "price_change" in assumptions
        has_profit_model = all(
            self._has_var(toolbox, k) for k in ("volume_units", "base_price_cny_per_unit", "unit_variable_cost_cny", "fixed_cost_cny")
        )
        has_revenue_only = self._has_var(toolbox, "total_revenue_cny") and self._has_var(toolbox, "cloth_revenue_cny")
        fact_claim_ids = [f"TMP-CLAIM-{i}" for i in range(1, len(toolbox.admitted) + 1)]
        hypotheses: list[HypothesisDraft] = []
        gaps: list[GapDraft] = []

        if has_profit_model:
            price_change = assumptions.get("price_change", Decimal("0"))
            target = assumptions.get("target_profit_cny")
            statement = (
                "若公司实际成交价较基期上涨（幅度为用户假设），且销量、单位变动成本与固定成本保持基期水平，"
                "则简化经营利润将随之提升"
            )
            if target is not None:
                statement += "，并可能达到目标利润"
            invalidation = [
                "公司披露的实际成交价涨幅低于按公式倒推的临界涨幅",
                "销量、单位变动成本或固定成本偏离基期水平",
                "公司分部收入权重与基期披露不一致",
            ]
            assumed_values = {"price_change": price_change}
            if target is not None:
                assumed_values["target_profit_cny"] = target
            hypotheses.append(
                HypothesisDraft(
                    statement=statement,
                    horizon="下一份定期报告",
                    key_variables=["volume_units", "base_price_cny_per_unit", "unit_variable_cost_cny", "fixed_cost_cny"],
                    assumed_values=assumed_values,
                    claim_ids=fact_claim_ids,
                    support_evidence_ids=list(toolbox.admitted.keys()),
                    counter_evidence_ids=[],
                    invalidation_conditions=invalidation,
                    next_check_event="下一期定期报告或业绩说明会披露的分部收入、销量、实际成交价与单位成本",
                )
            )
            gaps.append(
                GapDraft(
                    kind="evidence_missing",
                    description="公司实际成交价涨幅仅有用户假设，尚未由公司披露证实；情景结论以假设成立为前提",
                    material_to_conclusion=True,
                    needed_material="公司公告、合同或定期报告中的实际成交价/已实现均价披露",
                    affected=["T-SCENARIO", "T-RISK"],
                )
            )
        elif has_revenue_only:
            price_change = assumptions.get("price_change")
            if price_change is not None:
                hypotheses.append(
                    HypothesisDraft(
                        statement=(
                            "若公司该产品实际成交价较基期上涨（幅度为用户假设），且销量与其他业务保持不变，"
                            "则产品收入与公司营业收入将按收入权重增加；利润变化取决于尚未披露的成本与销量"
                        ),
                        horizon="下一份定期报告",
                        key_variables=["total_revenue_cny", "cloth_revenue_cny"],
                        assumed_values={"price_change": price_change},
                        claim_ids=fact_claim_ids,
                        support_evidence_ids=list(toolbox.admitted.keys()),
                        counter_evidence_ids=[],
                        invalidation_conditions=[
                            "公司披露的实际成交价涨幅与用户假设不一致",
                            "销量或其他业务收入发生变化",
                            "电子布收入权重与基期披露不一致",
                        ],
                        next_check_event="公司下一期定期报告中的分部收入、实际成交价与销量披露",
                    )
                )
                gaps.append(
                    GapDraft(
                        kind="input_missing",
                        description="利润变化缺少单位变动成本、固定成本与销量输入，利润增速仍未知",
                        material_to_conclusion=True,
                        needed_material="公司定期报告中的销量、单位变动成本与固定成本披露",
                        affected=["T-SCENARIO"],
                    )
                )
            else:
                hypotheses.append(
                    HypothesisDraft(
                        statement=(
                            "行业指导报价上调尚未被证实传导至公司实际成交价；若公司实际成交价未上涨，"
                            "则本次调价不会增加公司收入或利润"
                        ),
                        horizon="下一份定期报告",
                        key_variables=["total_revenue_cny", "cloth_revenue_cny"],
                        assumed_values={},
                        claim_ids=fact_claim_ids,
                        support_evidence_ids=list(toolbox.admitted.keys()),
                        counter_evidence_ids=[],
                        invalidation_conditions=[
                            "公司披露实际成交价涨幅达到或超过行业指导报价涨幅",
                            "公司电子布收入权重与基期披露不一致",
                        ],
                        next_check_event="公司下一期定期报告或调价公告中的实际成交价与分部收入",
                    )
                )
                gaps.append(
                    GapDraft(
                        kind="input_missing",
                        description="仅有行业指导报价，缺少公司实际成交价涨幅",
                        material_to_conclusion=True,
                        needed_material="公司合同价、调价函或定期报告中的实际成交价/已实现均价",
                        affected=["T-SCENARIO"],
                    )
                )
        else:
            hypotheses.append(
                HypothesisDraft(
                    statement=f"关于“{brief.question}”的判断依赖尚未取得的基期经营数据",
                    horizon="下一份定期报告",
                    key_variables=[],
                    assumed_values=assumptions,
                    claim_ids=fact_claim_ids,
                    support_evidence_ids=list(toolbox.admitted.keys()),
                    invalidation_conditions=["取得基期经营数据后重新验证"],
                    next_check_event="公司下一期定期报告",
                )
            )
        return FindingBatch(task_id=task.task_id, hypotheses=hypotheses, gaps=gaps)

    def _task_t_counter(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        drafts: list[CounterEvidenceDraft] = []
        gaps: list[GapDraft] = []
        for query in COUNTER_QUERIES:
            try:
                res = toolbox.search_sources(query)
                hit_ids = [h["evidence_id"] for h in res.get("hits", []) if h.get("status") == "admitted"]
                if hit_ids:
                    result_text = f"命中 {len(hit_ids)} 条相关已准入证据：" + "、".join(hit_ids)
                else:
                    result_text = "未检索到相关披露（未查到，不等于不存在）"
                drafts.append(CounterEvidenceDraft(query=query, result=result_text, evidence_ids=hit_ids))
            except BudgetExceeded as exc:
                drafts.append(CounterEvidenceDraft(query=query, result="", unavailable_reason=f"检索预算不足：{exc}"))
                gaps.append(
                    GapDraft(
                        kind="tool_failure",
                        description=f"反证检索因预算不足未执行：{query}",
                        material_to_conclusion=False,
                        needed_material="提高检索预算或补充来源",
                        affected=["T-COUNTER"],
                    )
                )
                break
            except Exception as exc:
                drafts.append(CounterEvidenceDraft(query=query, result="", unavailable_reason=f"检索工具失败/超时：{exc}"))
                gaps.append(
                    GapDraft(
                        kind="tool_failure",
                        description=f"反证检索工具失败：{query}（{exc}）",
                        material_to_conclusion=False,
                        needed_material="重试反证检索",
                        affected=["T-COUNTER"],
                    )
                )
        return FindingBatch(task_id=task.task_id, counter_evidence=drafts, gaps=gaps)

    def _task_t_scenario(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        brief = toolbox.brief
        gaps: list[GapDraft] = []
        assumptions = brief.assumptions
        if "price_change" in assumptions and not (
            self._has_var(toolbox, "base_price_cny_per_unit") or self._has_var(toolbox, "cloth_revenue_cny")
        ):
            gaps.append(
                GapDraft(
                    kind="input_missing",
                    description="缺少基期售价或分部收入，无法计算价格变化的影响",
                    material_to_conclusion=True,
                    needed_material="公司基期售价与分部收入披露",
                    affected=["T-SCENARIO"],
                )
            )
        return FindingBatch(task_id=task.task_id, gaps=gaps)

    def _task_t_risk(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        next_checks = [
            NextCheckDraft(
                event="下一期定期报告：分部收入、销量、实际成交价与单位成本",
                timing="下一份定期报告",
                why="核对实际成交价涨幅是否达到临界值，以及成本与销量是否偏离基期",
            ),
            NextCheckDraft(
                event="公司调价公告、合同公告或业绩说明会记录",
                timing="持续关注",
                why="确认行业报价向公司实际成交价的传导及长协锁价安排",
            ),
        ]
        return FindingBatch(task_id=task.task_id, next_checks=next_checks)

    def _task_t_financials(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        claims: list[ClaimDraft] = []
        gaps: list[GapDraft] = []
        for ev in toolbox.admitted.values():
            if ev.metric in {"total_revenue", "segment_revenue", "volume", "price", "unit_variable_cost", "fixed_cost"}:
                claims.append(ClaimDraft(text=ev.quote.rstrip("。"), claim_type="disclosed_fact", support_evidence_ids=[ev.evidence_id]))
        gaps.append(
            GapDraft(
                kind="input_missing",
                description="缺少完整三表与 DCF 模型输入，完整估值模型暂不提供；仅按可得数据给出简化情景或显示缺口",
                material_to_conclusion=False,
                needed_material="完整历史三表、股本、同期市价与现金流预测输入",
                affected=["T-FINANCIALS"],
            )
        )
        return FindingBatch(task_id=task.task_id, claims=claims, gaps=gaps)

    def _task_t_conclusion(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        return FindingBatch(task_id=task.task_id)

    def _task_t_rewrite(self, task: Any, toolbox: Toolbox) -> FindingBatch:
        return FindingBatch(task_id=task.task_id)


# ---------------------------------------------------------------------------
# DeepSeek 研究员（真实模型路径；需要服务端密钥）
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """你是投研工作台的研究员。只能通过给定工具读取本次授权的只读证据，不得编造证据 ID、数字或来源。
严格遵守当前方法卡与用户给出的必答任务。所有事实论断必须给出已准入证据 ID，摘要必须能回到原文。
情景、用户假设与已披露事实必须分开表述；缺少输入时写入 gaps，不得自行填补计算结果。
工具调用从简：优先 lookup_financials 与 read_evidence；search_sources 只检索必要关键词（通常 1-2 次），不要重复检索同一关键词。
真实公司（market 不是 DEMO）且缺少三表/公告证据时，先各调用一次 fetch_financials 与 fetch_announcements 获取真实数据；
它们返回的记录已自动准入并生成财务变量，可直接引用其中的 evidence_id，无需再用 candidate_variables 重复登记；
同一类数据在整个研究轮次只取一次，优先复用已返回结果，不要通过修改 periods 或 days 重复抓取；
获取失败时把失败原因写入 gaps（kind=tool_failure 或 service_limited），不得编造数字。
claims[].text 只写自然语言的事实/推断陈述，不要写入证据 ID、来源 ID、字段名、证券代码等元数据（这些放在 support_evidence_ids 等字段里）。
最终只输出一个 JSON 对象（FindingBatch），只允许以下字段，禁止添加任何额外字段：
task_id,
claims[{text, claim_type, support_evidence_ids, oppose_evidence_ids, dispute_reason}],
hypotheses[{statement, horizon, key_variables, assumed_values, claim_ids, support_evidence_ids, counter_evidence_ids, invalidation_conditions, next_check_event}],
candidate_variables[{variable_key, value, unit, period, period_type, value_type, source_evidence_id, label}],
counter_evidence[{query, result, evidence_ids, unavailable_reason}],
gaps[{kind, description, material_to_conclusion, needed_material, affected}],
next_checks[{event, timing, why}]
取值约束：
- claim_type 只能是 disclosed_fact / relayed / inferred；period_type 只能是 single_quarter / cumulative / annual / point_in_time；value_type 只能是 actual / forecast / assumption。
- gaps[].kind 只能是 evidence_missing / input_missing / disclosure_absent / source_excluded / tool_failure / service_limited / chapter_unavailable 之一，不得自造类别。
- hypotheses[].assumed_values 必须是 {"键": 数字} 形式的 JSON 对象（如 {"price_change": "0.05"}），不得写成数组或带说明文字的字符串；没有数字时输出 {}。
- candidate_variables 的 value 必须是数字（不得带单位或说明），unit 照抄证据中的单位；有对应证据时必须输出候选变量，variable_key 仅可使用以下规范键：
  volume_units（销量，件/万件）、base_price_cny_per_unit（基期平均售价，元/件）、unit_variable_cost_cny（单位变动成本，元/件）、
  fixed_cost_cny（固定成本，元/万元）、total_revenue_cny（营业收入，元/万元/亿元）、cloth_revenue_cny（电子布分部收入，元/万元/亿元）。
- material_to_conclusion 为布尔值 true/false；证据 ID 列表只填真实存在的证据 ID。
不要输出任何 JSON 以外的文字，也不要使用 Markdown 代码块。"""


class DeepSeekResearcher:
    """用 LangChain create_agent 构建研究员，工具调用与结构化输出受程序校验。"""

    kind = "deepseek"

    def __init__(self, settings: Any, store: Any, run_id: str, budget_id: str, toolbox: Toolbox):
        from langchain_openai import ChatOpenAI

        self.settings = settings
        self.store = store
        self.run_id = run_id
        self.budget_id = budget_id
        self.toolbox = toolbox
        self.model = ChatOpenAI(
            model=settings.deepseek_model,
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            temperature=0,
            timeout=60,
            max_retries=0,  # 重试由上层统一控制，避免框架与 HTTP 层叠加重试
        )
        self.tools = self._build_tools()

    def _build_tools(self) -> list[Any]:
        from langchain_core.tools import StructuredTool

        tb = self.toolbox

        def search_sources(query: str) -> str:
            """检索本次授权材料，返回证据 ID 与有限摘要。"""
            try:
                return json.dumps(tb.search_sources(query), ensure_ascii=False)
            except Exception as exc:
                return json.dumps({"error": str(exc)}, ensure_ascii=False)

        def read_evidence(evidence_id: str) -> str:
            """读取一条已准入证据的原文与定位。"""
            return json.dumps(tb.read_evidence(evidence_id), ensure_ascii=False, default=str)

        def lookup_financials(metric: str, period: str | None = None) -> str:
            """查询结构化财务变量。"""
            return json.dumps(tb.lookup_financials(metric, period), ensure_ascii=False, default=str)

        def read_method(skill_id: str) -> str:
            """读取一张研究方法卡。"""
            return json.dumps(tb.read_method(skill_id), ensure_ascii=False)

        def fetch_financials(periods: int = 4) -> str:
            """获取真实财务三表（利润表/资产负债表/现金流量表，按报告期），返回已准入证据 ID 与数值。"""
            try:
                return json.dumps(tb.fetch_financials(periods), ensure_ascii=False, default=str)
            except Exception as exc:
                return json.dumps({"error": str(exc)}, ensure_ascii=False)

        def fetch_announcements(days: int = 90) -> str:
            """获取真实公告题录（标题、公告日期、原文链接），返回已准入证据 ID。"""
            try:
                return json.dumps(tb.fetch_announcements(days), ensure_ascii=False, default=str)
            except Exception as exc:
                return json.dumps({"error": str(exc)}, ensure_ascii=False)

        return [
            StructuredTool.from_function(search_sources, name="search_sources", description="检索本次授权材料，返回证据 ID 与有限摘要"),
            StructuredTool.from_function(read_evidence, name="read_evidence", description="读取一条已准入证据的原文与定位"),
            StructuredTool.from_function(lookup_financials, name="lookup_financials", description="查询结构化财务变量"),
            StructuredTool.from_function(read_method, name="read_method", description="读取一张研究方法卡"),
            StructuredTool.from_function(fetch_financials, name="fetch_financials", description="真实公司：获取财务三表（东财，含披露日期），返回已准入证据与数值"),
            StructuredTool.from_function(fetch_announcements, name="fetch_announcements", description="真实公司：获取公告题录（巨潮，含公告日期与原文链接）"),
        ]

    def _reserve_model_call(self, node: str, fingerprint: str) -> None:
        if not self.store.reserve_budget(self.budget_id, "model", 1):
            raise BudgetExceeded("模型调用预算已用尽")
        self.store.log_usage(self.run_id, node, "model", input_fingerprint=fingerprint, amount=1, status="ok")

    def run(self, tasks: list[Any], toolbox: Toolbox) -> ResearchOutcome:
        from langchain.agents import create_agent
        from langchain_core.messages import HumanMessage

        outcome = ResearchOutcome(researcher_kind=self.kind)
        brief = toolbox.brief
        main_card = load_card(select_main_card(brief.question, brief.mode, brief.chapters, brief.collect_only))

        for task in tasks:
            card = main_card
            if task.method_skill != main_card.id:
                try:
                    card = load_card(task.method_skill)
                except FileNotFoundError:
                    card = main_card
            prompt = (
                f"公司：{brief.subject.name}（{brief.subject.market}:{brief.subject.ticker}）\n"
                f"截止时刻：{brief.as_of.isoformat()}\n用户问题：{brief.question}\n"
                f"业务模式：{brief.mode}；深度：{brief.depth}\n"
                f"用户假设（只能作为情景，不得写成事实）：{json.dumps({k: str(v) for k, v in brief.assumptions.items()}, ensure_ascii=False)}\n"
                f"必答任务 {task.task_id}：{task.title}\n任务要求：{task.question}\n\n"
                f"方法卡 {card.id} v{card.version}（{card.scope}）：\n{card.body}\n\n"
                "请调用工具取证后提交 FindingBatch JSON。"
            )
            try:
                agent = create_agent(self.model, self.tools, system_prompt=SYSTEM_PROMPT)
                self._reserve_model_call("investigate", f"{task.task_id}:{brief.brief_id}")
                result = agent.invoke({"messages": [HumanMessage(content=prompt)]})
                content = self._last_ai_text(result)
                batch = self._parse_batch(content, task.task_id)
                if batch is None:
                    # 结构化输出失败最多修复一次
                    self._reserve_model_call("investigate", f"{task.task_id}:{brief.brief_id}:repair")
                    repair = agent.invoke(
                        {
                            "messages": [
                                HumanMessage(content=prompt),
                                *result.get("messages", [])[1:],
                                HumanMessage(
                                    content="上一次输出不是合法的 FindingBatch JSON。请只输出符合字段定义的 JSON，不要附加解释。"
                                ),
                            ]
                        }
                    )
                    content = self._last_ai_text(repair)
                    batch = self._parse_batch(content, task.task_id)
                if batch is None:
                    outcome.diagnostics.append({"task_id": task.task_id, "error": "structured_output_failed", "raw": content[:2000]})
                    batch = FindingBatch(
                        task_id=task.task_id,
                        gaps=[
                            GapDraft(
                                kind="service_limited",
                                description="模型结构化输出连续两次失败，已保存诊断",
                                material_to_conclusion=False,
                                needed_material="重试研究任务",
                                affected=[task.task_id],
                            )
                        ],
                    )
                outcome.batches.append(batch)
                outcome.counter_queries.extend(batch.counter_evidence)
                outcome.model_calls += 1
            except BudgetExceeded as exc:
                outcome.diagnostics.append({"task_id": task.task_id, "error": f"budget_exceeded: {exc}"})
                outcome.batches.append(
                    FindingBatch(
                        task_id=task.task_id,
                        gaps=[
                            GapDraft(
                                kind="tool_failure",
                                description=f"模型调用预算不足，任务 {task.task_id} 未完成",
                                material_to_conclusion=False,
                                needed_material="提高预算或缩减任务范围",
                                affected=[task.task_id],
                            )
                        ],
                    )
                )
                break
            except Exception as exc:
                outcome.diagnostics.append({"task_id": task.task_id, "error": f"{type(exc).__name__}: {exc}"})
                outcome.batches.append(
                    FindingBatch(
                        task_id=task.task_id,
                        gaps=[
                            GapDraft(
                                kind="service_limited",
                                description=f"模型服务调用失败：{type(exc).__name__}",
                                material_to_conclusion=False,
                                needed_material="检查模型服务配置后重试",
                                affected=[task.task_id],
                            )
                        ],
                    )
                )
        return outcome

    @staticmethod
    def _last_ai_text(result: dict[str, Any]) -> str:
        messages = result.get("messages", [])
        for msg in reversed(messages):
            if getattr(msg, "type", "") == "ai":
                content = msg.content
                if isinstance(content, list):
                    return "".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content)
                return str(content)
        return ""

    @staticmethod
    def _parse_batch(text: str, task_id: str) -> FindingBatch | None:
        raw = text.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1:
            return None
        try:
            data = json.loads(raw[start : end + 1])
            if not isinstance(data, dict):
                return None
            data.setdefault("task_id", task_id)
            return FindingBatch.model_validate(_sanitize_batch_payload(data))
        except Exception:
            return None


# ---------------------------------------------------------------------------
# 模型草稿载荷归一化：只收敛可容错的形式（额外键、枚举别名、数字格式），
# 必填字段缺失仍视为结构化输出失败并触发一次修复。
# ---------------------------------------------------------------------------

GAP_KINDS = {"evidence_missing", "input_missing", "disclosure_absent", "source_excluded", "tool_failure", "service_limited", "chapter_unavailable"}
CLAIM_TYPES = {"disclosed_fact", "relayed", "inferred"}
PERIOD_TYPES = {"single_quarter", "cumulative", "annual", "point_in_time"}
VALUE_TYPES = {"actual", "forecast", "assumption"}

_BATCH_KEYS = {"task_id", "claims", "hypotheses", "candidate_variables", "counter_evidence", "gaps", "next_checks"}
_CLAIM_KEYS = {"text", "claim_type", "support_evidence_ids", "oppose_evidence_ids", "dispute_reason"}
_HYP_KEYS = {"statement", "horizon", "key_variables", "assumed_values", "claim_ids", "support_evidence_ids", "counter_evidence_ids", "invalidation_conditions", "next_check_event"}
_VAR_KEYS = {"variable_key", "value", "unit", "period", "period_type", "value_type", "source_evidence_id", "label"}
_COUNTER_KEYS = {"query", "result", "evidence_ids", "unavailable_reason"}
_GAP_KEYS = {"kind", "description", "material_to_conclusion", "needed_material", "affected"}
_CHECK_KEYS = {"event", "timing", "why"}


def _to_decimal_str(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            return str(Decimal(str(value)))
        except Exception:
            return None
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
            return None
        try:
            return str(Decimal(text))
        except Exception:
            return None
    return None


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v) for v in value if isinstance(v, (str, int, float)) and str(v).strip()]


def _assumed_number(raw: Any) -> str | None:
    """假设值允许带说明（如 "0.05（用户假设）"）或百分号（"5%" → 0.05），仅用于草稿展示。"""
    if isinstance(raw, str):
        text = re.split(r"[（(]", raw.strip().replace(",", ""), maxsplit=1)[0].strip()
        percent = text.endswith("%") or text.endswith("％")
        if percent:
            text = text[:-1].strip()
        num = _to_decimal_str(text)
        if num is None:
            return None
        return str(Decimal(num) / 100) if percent else num
    return _to_decimal_str(raw)


def _assumed_values(value: Any) -> dict[str, str]:
    """模型有时把假设写成数组或带说明的字符串；只保留可解析为数字的键值（程序会以用户假设覆盖）。"""
    out: dict[str, str] = {}
    if isinstance(value, dict):
        items = list(value.items())
    elif isinstance(value, list):
        items = []
        for item in value:
            if isinstance(item, str) and "=" in item:
                items.append(tuple(item.split("=", 1)))
    else:
        items = []
    for key, raw in items:
        num = _assumed_number(raw)
        if isinstance(key, str) and key.strip() and num is not None:
            out[key.strip()] = num
    return out


def _bool_or(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "是", "yes"):
            return True
        if low in ("false", "否", "no"):
            return False
    return default


def _sanitize_batch_payload(data: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {k: data[k] for k in _BATCH_KEYS if k in data}

    claims = []
    for item in data.get("claims") or []:
        if not isinstance(item, dict):
            continue
        c = {k: item[k] for k in _CLAIM_KEYS if k in item}
        if c.get("claim_type") not in CLAIM_TYPES:
            c["claim_type"] = "inferred" if "claim_type" in c else "disclosed_fact"
        for k in ("support_evidence_ids", "oppose_evidence_ids"):
            if k in c:
                c[k] = _str_list(c[k])
        if "dispute_reason" in c and not isinstance(c["dispute_reason"], str):
            c["dispute_reason"] = None
        claims.append(c)
    if "claims" in data:
        clean["claims"] = claims

    hypotheses = []
    for item in data.get("hypotheses") or []:
        if not isinstance(item, dict):
            continue
        h = {k: item[k] for k in _HYP_KEYS if k in item}
        for k in ("key_variables", "claim_ids", "support_evidence_ids", "counter_evidence_ids", "invalidation_conditions"):
            if k in h:
                h[k] = _str_list(h[k])
        if "assumed_values" in h:
            h["assumed_values"] = _assumed_values(h["assumed_values"])
        for k in ("statement", "horizon", "next_check_event"):
            if k in h and not isinstance(h[k], str):
                h[k] = str(h[k])
        hypotheses.append(h)
    if "hypotheses" in data:
        clean["hypotheses"] = hypotheses

    variables = []
    for item in data.get("candidate_variables") or []:
        if not isinstance(item, dict):
            continue
        v = {k: item[k] for k in _VAR_KEYS if k in item}
        num = _to_decimal_str(v.get("value"))
        if num is None or not str(v.get("variable_key") or "").strip():
            continue
        v["value"] = num
        v["variable_key"] = str(v["variable_key"]).strip()
        v["unit"] = str(v.get("unit") or "")
        v["label"] = str(v.get("label") or v["variable_key"])
        v["period_type"] = v["period_type"] if v.get("period_type") in PERIOD_TYPES else "annual"
        v["value_type"] = v["value_type"] if v.get("value_type") in VALUE_TYPES else "actual"
        if v.get("period") is not None:
            v["period"] = str(v["period"])
        if v.get("source_evidence_id") is not None:
            v["source_evidence_id"] = str(v["source_evidence_id"])
        variables.append(v)
    if "candidate_variables" in data:
        clean["candidate_variables"] = variables

    counters = []
    for item in data.get("counter_evidence") or []:
        if not isinstance(item, dict):
            continue
        c = {k: item[k] for k in _COUNTER_KEYS if k in item}
        if "evidence_ids" in c:
            c["evidence_ids"] = _str_list(c["evidence_ids"])
        counters.append(c)
    if "counter_evidence" in data:
        clean["counter_evidence"] = counters

    gaps = []
    for item in data.get("gaps") or []:
        if not isinstance(item, dict):
            continue
        g = {k: item[k] for k in _GAP_KEYS if k in item}
        g["kind"] = g["kind"] if g.get("kind") in GAP_KINDS else "evidence_missing"
        if "description" in g and not isinstance(g["description"], str):
            g["description"] = str(g["description"])
        if "material_to_conclusion" in g:
            g["material_to_conclusion"] = _bool_or(g["material_to_conclusion"], True)
        if "needed_material" in g and not isinstance(g["needed_material"], str):
            g["needed_material"] = str(g["needed_material"])
        if "affected" in g:
            g["affected"] = _str_list(g["affected"])
        gaps.append(g)
    if "gaps" in data:
        clean["gaps"] = gaps

    checks = []
    for item in data.get("next_checks") or []:
        if not isinstance(item, dict):
            continue
        n = {k: item[k] for k in _CHECK_KEYS if k in item}
        for k in ("event", "timing", "why"):
            if k in n and not isinstance(n[k], str):
                n[k] = str(n[k])
        checks.append(n)
    if "next_checks" in data:
        clean["next_checks"] = checks

    return clean


def create_researcher(settings: Any, brief: Any) -> tuple[Any | None, str | None]:
    """按配置选择研究员。返回 (researcher, service_limited_reason)。

    DEMO 演示公司始终使用确定性离线演示研究员（虚构 fixture，不调用模型）；
    真实公司仅在配置模型密钥后使用 DeepSeek 研究员，否则明确返回服务限制。
    """
    if brief.subject.market == "DEMO":
        return DemoResearcher(), None
    if settings.llm_enabled:
        return DeepSeekResearcher, None
    return None, "未配置模型密钥（LLM_PROVIDER/DEEPSEEK_API_KEY），真实公司研究当前不可用；可配置密钥后重试，或使用 DEMO 演示公司"


def apply_claim_verification(
    findings: FindingsRecord,
    admitted: list[Evidence],
    run_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """对 FindingsRecord 中每个论断执行程序核验，返回 (claims, diagnostics)。"""
    from .domain.schemas import Claim

    evidence_index = {e.evidence_id: e for e in admitted}
    claims: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    seq = 0
    for batch in findings.batches:
        results = verify_claims(batch.claims, admitted, task_id=batch.task_id)
        for draft, res in zip(batch.claims, results):
            seq += 1
            claim_id = f"CLM-{run_id.split('-')[-1]}-{seq:02d}"
            if res["verified"]:
                claim = Claim(
                    claim_id=claim_id,
                    text=draft.text,
                    claim_type=draft.claim_type,
                    support_evidence_ids=draft.support_evidence_ids,
                    oppose_evidence_ids=draft.oppose_evidence_ids,
                    verification_status="verified",
                    task_id=batch.task_id,
                )
            else:
                claim = Claim(
                    claim_id=claim_id,
                    text=draft.text,
                    claim_type=draft.claim_type,
                    support_evidence_ids=draft.support_evidence_ids,
                    oppose_evidence_ids=draft.oppose_evidence_ids,
                    verification_status="rejected",
                    dispute_reason="；".join(res["issues"]),
                    task_id=batch.task_id,
                    human_review=True,
                )
                diagnostics.append({"claim_id": claim_id, "issues": res["issues"], "text": draft.text})
            claims.append(claim.model_dump(mode="json"))
    return claims, diagnostics
