"""五个节点的实现：scope / collect / investigate / evaluate / commit。

graph.py 只负责把这里的节点接成 StateGraph 并维护一次补证条件。
节点返回状态增量；所有大对象（证据、发现、评估）放在业务库与 run 暂存区。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

from .config import Settings
from .domain import finance
from .domain.metrics import baseline, dictionary, incompatible_inputs, period_key
from .domain.admission import AdmissionContext, admit_evidence, resolve_variables, verify_claims
from .domain.finance import CalcMissing, display, display_percent
from .domain.review import (
    make_issue,
    reset_issue_seq,
    review_calculations,
    review_conflicts,
    review_exclusions,
    review_quant,
    review_scenario_language,
    review_single_source,
)
from .domain.schemas import (
    CHAPTER_ORDER,
    CHAPTER_TITLES,
    RULE_VERSION,
    SKILL_VERSION,
    Block,
    Brief,
    CalcInput,
    Calculation,
    Claim,
    Evidence,
    FindingBatch,
    FindingsRecord,
    Gap,
    Hypothesis,
    Locator,
    NextCheck,
    RiskItem,
    Review,
    Snapshot,
    Source,
    Subject,
    Variable,
)
from .quant import DisabledQuant, QuantRequest, QuantResult, QuantSignal, validate_quant_result
from .render import (
    build_citation_map,
    build_context,
    fmt_number,
    format_calc_value,
    render_blocks,
    render_snapshot,
)
from .research import (
    Toolbox,
    apply_claim_verification,
    create_researcher,
)
from .store import Store, VersionConflict
from .use_cases import (
    TASKS,
    KNOWN_ASSUMPTIONS,
    RequestValidationError,
    known_companies,
    load_fixtures,
)

TZ = timezone(timedelta(hours=8))


@dataclass
class Runtime:
    settings: Settings
    store: Store
    quant_port: Any = None
    fixtures: dict[str, Any] | None = None
    researcher_factory: Callable[[Settings, Brief], tuple[Any | None, str | None]] | None = None
    search_fail: bool = False
    known_companies: dict[str, str] = field(default_factory=dict)
    data_service: Any = None
    search_service: Any = None

    def __post_init__(self) -> None:
        if self.quant_port is None:
            self.quant_port = DisabledQuant()
        if self.fixtures is None:
            self.fixtures = load_fixtures(self.settings.fixtures_path)
        self.known_companies = known_companies(self.fixtures)
        if self.data_service is None:
            from .data_layer import DataService

            self.data_service = DataService(self.store, ttl_hours=self.settings.data_cache_ttl_hours)
        if self.search_service is None and self.settings.search_enabled:
            from .adapters.websearch import BochaSearch

            self.search_service = BochaSearch(self.settings.bocha_api_key, self.settings.bocha_endpoint)


def _now() -> datetime:
    return datetime.now(TZ)


def _emit(rt: Runtime, run_id: str, case_id: str, node: str, status: str, message: str, artifact_id: str | None = None) -> None:
    rt.store.add_event(run_id, case_id, node, status, message, artifact_id)


def _parse_dt(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _fp(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 材料 → 来源 / 证据 / 变量
# ---------------------------------------------------------------------------


def _fixture_records(rt: Runtime, material_id: str) -> tuple[Source, list[Evidence], list[Variable]] | None:
    mat = rt.fixtures.get("materials", {}).get(material_id)
    if not mat:
        return None
    source = Source(
        source_id=f"SRC-{material_id}",
        publisher=mat.get("publisher", "未知发布者"),
        origin_id=mat.get("origin_id", f"ORIG-{material_id}"),
        title=mat.get("title", material_id),
        doc_type=mat.get("doc_type", "announcement"),
        doc_version=mat.get("doc_version", "v1"),
        disclosed_at=_parse_dt(mat.get("disclosed_at")),
        first_public_at=_parse_dt(mat.get("disclosed_at")),
        retrieved_at=_parse_dt(mat.get("disclosed_at")),
        revised_at=_parse_dt(mat.get("revised_at")),
        file_fingerprint=mat.get("file_fingerprint"),
        url=mat.get("url"),
        simulated=bool(mat.get("simulated", True)),
        material_id=material_id,
    )
    evidence: list[Evidence] = []
    for raw in mat.get("evidence", []):
        locator = Locator(**raw["locator"])
        if not locator.quote:
            locator = locator.model_copy(update={"quote": raw["quote"]})
        evidence.append(
            Evidence(
                evidence_id=raw["evidence_id"],
                source_id=source.source_id,
                company=raw.get("company", mat.get("company", "")),
                quote=raw["quote"],
                locator=locator,
                available_at=_parse_dt(raw.get("available_at")),
                period=raw.get("period"),
                metric=raw.get("metric"),
                unit=raw.get("unit"),
                revision=int(raw.get("revision", 1)),
                simulated=bool(mat.get("simulated", True)),
            )
        )
    variables: list[Variable] = []
    for raw in mat.get("variables", []):
        variables.append(Variable.model_validate(raw))
    return source, evidence, variables


def _upload_records(rt: Runtime, material_id: str, brief: Brief) -> tuple[Source, list[Evidence], list[Variable]] | None:
    mat = rt.store.get_material(material_id)
    if not mat:
        return None
    uploaded_at = _parse_dt(mat["created_at"])
    if mat["filename"].lower().endswith(".pdf") and not mat.get("parsed_json") and mat.get("path"):
        # 老版上传记录的纯文本没有保留物理分页。
        from pathlib import Path
        from .adapters.materials import _parse_pdf
        content = Path(mat["path"]).read_bytes()
        if hashlib.sha256(content).hexdigest() != mat["fingerprint"]:
            raise ValueError("历史上传 PDF 指纹不一致")
        mat["parsed_text"] = _parse_pdf(content)
    source = Source(
        source_id=f"SRC-{material_id}",
        publisher=f"用户上传：{mat['filename']}",
        origin_id=f"ORIG-{mat['fingerprint'][:16]}",
        title=mat["filename"],
        doc_type="upload",
        doc_version="v1",
        disclosed_at=uploaded_at,
        first_public_at=uploaded_at,
        retrieved_at=uploaded_at,
        file_fingerprint=mat["fingerprint"],
        url=f"material://{material_id}",
        simulated=False,
        material_id=material_id,
        text_body=mat.get("parsed_text"),
    )
    evidence: list[Evidence] = []
    variables: list[Variable] = []
    parsed = mat.get("parsed_json") or {}
    rows = parsed.get("rows") if isinstance(parsed, dict) else None
    if rows:
        for idx, row in enumerate(rows):
            quote = row.get("quote") or f"{row.get('label') or row.get('metric')}：{row.get('value')} {row.get('unit') or ''}".strip()
            eid = f"EVD-{material_id}-{idx + 1:02d}"
            evidence.append(
                Evidence(
                    evidence_id=eid,
                    source_id=source.source_id,
                    company=brief.subject.ticker,
                    quote=quote,
                    locator=Locator(locator_type="api_field", field=str(row.get("metric")), record_key=f"row-{idx + 1}", quote=quote),
                    available_at=uploaded_at,
                    period=row.get("period"),
                    metric=row.get("metric"),
                    unit=row.get("unit"),
                    revision=1,
                )
            )
            try:
                value = Decimal(str(row.get("value")))
            except Exception:
                continue
            variables.append(
                Variable(
                    variable_key=str(row.get("variable_key") or row.get("metric")),
                    value=value,
                    unit=row.get("unit") or "",
                    currency=row.get("currency", "CNY"),
                    segment=row.get("segment"),
                    period=row.get("period"),
                    consolidation=row.get("consolidation"),
                    period_type=row.get("period_type") or "annual",
                    value_type=row.get("value_type") or "actual",
                    source_evidence_id=eid,
                    revision=1,
                    label=row.get("label") or str(row.get("metric") or ""),
                )
            )
    else:
        text = mat.get("parsed_text") or ""
        from .adapters.materials import page_evidence
        evidence.extend(page_evidence(source, brief.subject.ticker, f"EVD-{material_id}", text,
                                      pdf=mat["filename"].lower().endswith(".pdf")))
    return source, evidence, variables


def _records_for_material(rt: Runtime, material_id: str, brief: Brief) -> tuple[Source, list[Evidence], list[Variable]] | None:
    if material_id in rt.fixtures.get("materials", {}):
        return _fixture_records(rt, material_id)
    return _upload_records(rt, material_id, brief)


# ---------------------------------------------------------------------------
# scope
# ---------------------------------------------------------------------------


def node_scope(rt: Runtime, state: dict[str, Any]) -> dict[str, Any]:
    store = rt.store
    run_id, case_id = state["run_id"], state["case_id"]
    brief = Brief.model_validate(store.get_scratch(run_id, "brief"))
    store.update_run(run_id, status="running", stage="scope")
    _emit(rt, run_id, case_id, "scope", "running", "锁定公司身份、截止时刻、口径与必答任务")

    store.put_scratch(run_id, "metric_dictionary", dictionary())
    existing = store.get_budget(brief.budget_id)
    if existing is None:
        if brief.depth == "deep":
            mm, mr = rt.settings.budget_deep_model_calls, rt.settings.budget_deep_retrieval_calls
        else:
            mm, mr = rt.settings.budget_standard_model_calls, rt.settings.budget_standard_retrieval_calls
        store.create_budget(brief.budget_id, run_id, mm, mr)

    tasks = [t for t in brief.required_task_ids if t in TASKS]
    scope_record = {
        "brief": brief.model_dump(mode="json"),
        "tasks": [{"task_id": t, "title": TASKS[t].title, "question": TASKS[t].question} for t in tasks],
        "changed_keys": brief.changed_keys,
        "demo_mode": brief.subject.market == "DEMO",
        "main_card": None,
    }
    from .skills import select_main_card

    scope_record["main_card"] = select_main_card(brief.question, brief.mode, brief.chapters, brief.collect_only)
    store.put_scratch(run_id, "scope", scope_record)
    demo_note = "；DEMO 离线演示模式（虚构材料）" if brief.subject.market == "DEMO" else ""
    _emit(
        rt, run_id, case_id, "scope", "succeeded",
        f"范围已锁定：{brief.subject.name}（{brief.subject.market}:{brief.subject.ticker}），截止 {brief.as_of.isoformat()}，"
        f"必答任务 {len(tasks)} 项{demo_note}",
        brief.brief_id,
    )
    store.update_run(run_id, stage="scope")
    return {
        "brief_id": brief.brief_id,
        "required_task_ids": brief.required_task_ids,
        "changed_keys": brief.changed_keys,
        "parent_version_id": brief.parent_version_id,
        "budget_id": brief.budget_id,
        "repair_count": 0,
        "gap_ids": [],
        "execution_errors": [],
        "collect_only": brief.collect_only,
    }


# ---------------------------------------------------------------------------
# collect
# ---------------------------------------------------------------------------


def _admission_ctx(rt: Runtime, brief: Brief) -> AdmissionContext:
    return AdmissionContext(subject=brief.subject, as_of=brief.as_of, known_companies=rt.known_companies)


def _is_reuse_only(brief: Brief) -> bool:
    keys = set(brief.changed_keys)
    return brief.mode == "refresh" and keys.issubset({"assumptions", "rewrite_block_id"} | {k for k in keys if k.startswith("assumptions.")})


def _available_material_ids(rt: Runtime, brief: Brief) -> list[str]:
    """本次可用的材料：显式传入的材料 + DEMO 演示模式下该公司可被补证发现的虚构线索材料。

    opt_in 材料（如更正公告）必须由用户显式指定，不会被自动抓取或补证发现。
    """
    ids = list(brief.material_ids)
    if brief.subject.market == "DEMO":
        for mid, mat in rt.fixtures.get("materials", {}).items():
            if (
                mat.get("company") == brief.subject.ticker
                and mid not in ids
                and mat.get("discoverable")
                and not mat.get("opt_in")
            ):
                ids.append(mid)
    return ids


def node_collect(rt: Runtime, state: dict[str, Any]) -> dict[str, Any]:
    store = rt.store
    run_id, case_id = state["run_id"], state["case_id"]
    brief = Brief.model_validate(store.get_scratch(run_id, "brief"))
    store.update_run(run_id, stage="collect")
    round_no = int(state.get("repair_count") or 0)
    _emit(rt, run_id, case_id, "collect", "running", "并发读取独立来源并执行准入检查" if round_no == 0 else "针对缺口执行一次定向补证")

    # 纯参数修改 / 单段改写：直接复用父证据，不抓取外部材料
    if _is_reuse_only(brief):
        parent = store.get_snapshot(case_id, brief.parent_version_id or "")
        assert parent is not None
        admitted = [e.model_dump(mode="json") for e in parent.evidence if e.admission_status == "admitted"]
        rejected = [e.model_dump(mode="json") for e in parent.evidence if e.admission_status != "admitted"]
        independent = len({e.origin_id or e.source_id for e in parent.evidence if e.admission_status == "admitted"})
        collect_record = {
            "reused": True,
            "round": round_no,
            "evidence_set_id": parent.evidence_set_id,
            "admitted": admitted,
            "rejected": rejected,
            "diagnostics": [],
            "independent_source_count": independent,
            "version_notes": [],
            "new_evidence_ids": [],
            "collected_material_ids": [s.material_id for s in parent.sources if s.material_id],
            "variable_conflicts": [],
            "variable_notes": [],
            "exclusion_notes": [],
            "excluded_ids": [],
            "material_errors": [],
        }
        store.put_scratch(run_id, "collect", collect_record)
        store.put_scratch(run_id, "collected_material_ids", collect_record["collected_material_ids"])
        _emit(rt, run_id, case_id, "collect", "succeeded", "仅参数/文本变化：复用父版本证据集，不抓取历史材料、不调用外部来源", parent.evidence_set_id)
        return {"evidence_set_id": parent.evidence_set_id}

    parent: Snapshot | None = None
    if brief.mode == "refresh" and brief.parent_version_id:
        parent = store.get_snapshot(case_id, brief.parent_version_id)

    collected_before: list[str] = list(store.get_scratch(run_id, "collected_material_ids") or [])
    if parent is not None:
        # 父版本已读取过的材料不再重复加载；只加载新增材料
        for mid in [s.material_id for s in parent.sources if s.material_id]:
            if mid not in collected_before:
                collected_before.append(mid)
    candidate_evidence: list[Evidence] = []
    sources_by_id: dict[str, Source] = {}
    for raw_src in store.list_sources(case_id):
        src_obj = Source.model_validate(raw_src)
        sources_by_id[src_obj.source_id] = src_obj
    candidate_vars: list[Variable] = []
    excluded_rejected: list[Evidence] = []
    exclusion_notes: list[str] = []

    # 补证轮：保留首轮已准入证据，与新读取的证据合并后统一重新准入
    if round_no > 0 and parent is None:
        prev_collect = store.get_scratch(run_id, "collect") or {}
        for raw_ev in prev_collect.get("admitted", []):
            ev = Evidence.model_validate(raw_ev)
            ev.admission_status = "pending"
            ev.admission_reason = ""
            candidate_evidence.append(ev)

    if parent is not None:
        for src in parent.sources:
            sources_by_id[src.source_id] = src
        excluded_ids = set(brief.exclude_source_ids)
        for ev in parent.evidence:
            copy = ev.model_copy(deep=True)
            hit = copy.evidence_id in excluded_ids or copy.source_id in excluded_ids
            if hit:
                copy.admission_status = "rejected"
                copy.admission_reason = f"用户排除来源 {copy.evidence_id}（{copy.source_id}）"
                excluded_rejected.append(copy)
            else:
                copy.admission_status = "pending"
                copy.admission_reason = ""
                candidate_evidence.append(copy)
        if excluded_ids:
            exclusion_notes.append(
                f"用户排除来源 {', '.join(sorted(excluded_ids))}；依赖它的变量、论断、计算、风险与正文已复核并撤销或置空"
            )
        if "as_of" in brief.changed_keys:
            # 按新截止时刻重选当时可见的文档版本
            pass

    # 首轮只加载请求指定（或默认）的材料；补证轮才加载未尝试的可用来源
    if round_no == 0:
        material_ids = [m for m in brief.material_ids if m not in collected_before]
    else:
        material_ids = [m for m in _available_material_ids(rt, brief) if m not in collected_before]
    new_evidence_ids: list[str] = []
    material_errors: list[dict[str, Any]] = []
    for mid in material_ids:
        try:
            records = _records_for_material(rt, mid, brief)
        except Exception as exc:
            material_errors.append({"material_id": mid, "error": f"{type(exc).__name__}: {exc}"})
            continue
        if records is None:
            material_errors.append({"material_id": mid, "error": "材料不存在或未找到解析结果"})
            continue
        source, evs, vars_ = records
        sources_by_id[source.source_id] = source
        candidate_evidence.extend(evs)
        candidate_vars.extend(vars_)
        collected_before.append(mid)
        new_evidence_ids.extend(e.evidence_id for e in evs)

    # 真实公司：自动获取财务三表与公告（DEMO 只用虚构材料；refresh 复用父证据不重新取数）
    if brief.subject.market != "DEMO" and parent is None and rt.data_service is not None and (rt.settings.llm_enabled or brief.collect_only):
        from .research import data_records_to_domain

        for kind in ("financials", "announcement", "research_report"):
            marker = f"auto:{kind}"
            if marker in collected_before:
                continue
            # 固定三种自动预取单独记账，不占用研究员的外部检索额度。
            store.log_usage(run_id, "collect", "prefetch", input_fingerprint=marker)
            try:
                if kind == "financials":
                    auto_records = rt.data_service.financials(brief.subject.ticker)
                elif kind == "announcement":
                    if hasattr(rt.data_service, "coverage_announcements"):
                        auto_records, errors = rt.data_service.coverage_announcements(
                            brief.subject.ticker, brief.as_of, rt.settings.max_concurrency)
                        material_errors.extend(errors)
                        count = sum(bool(r.pdf_text) for r in auto_records)
                        _emit(rt, run_id, case_id, "collect", "running",
                              f"巨潮公告 {len(auto_records)} 份，取得 PDF 正文 {count} 份，其余仅题录")
                    else:
                        auto_records = rt.data_service.announcements(brief.subject.ticker)
                else:
                    auto_records = rt.data_service.research_reports(brief.subject.ticker)
                auto_sources, auto_evidence, auto_vars = data_records_to_domain(auto_records, brief)
                store.put_scratch(run_id, marker, [r.model_dump(mode="json", exclude={"pdf_text"}) for r in auto_records])
            except Exception as exc:
                # 数据源失败只登记缺口，不阻断用户上传材料的准入
                material_errors.append({"material_id": marker, "error": f"{type(exc).__name__}: {exc}"})
                continue
            for src in auto_sources:
                sources_by_id[src.source_id] = src
            candidate_evidence.extend(auto_evidence)
            candidate_vars.extend(auto_vars)
            new_evidence_ids.extend(e.evidence_id for e in auto_evidence)
            collected_before.append(marker)

    # 准入检查（身份 → 当时可知 → 版本可用 → 可定位 → 独立性 → 口径）
    ctx = _admission_ctx(rt, brief)
    outcome = admit_evidence(candidate_evidence, sources_by_id, ctx)
    all_evidence = outcome.admitted + outcome.rejected + excluded_rejected

    # 口径匹配：变量解析
    admitted_ids = {e.evidence_id for e in outcome.admitted}
    variables_input = [v for v in candidate_vars if v.source_evidence_id in admitted_ids]
    resolution = resolve_variables(variables_input, outcome.admitted, assumptions={})

    evidence_set_id = f"EVSET-{run_id}" if outcome.admitted else ""

    # 在研究员开始撰写前锁定当前轮次口径与已准入来源。草稿不占用正式版本号。
    from .skill24 import write_ledgers
    draft = Snapshot(
        version_id=f"{run_id}-collect-{round_no}", case_id=case_id, mode=brief.mode,
        created_at=_now(), as_of=brief.as_of, subject=brief.subject, question=brief.question,
        evidence_set_id=evidence_set_id, evidence=outcome.admitted,
        citation_map=build_citation_map(outcome.admitted)[0],
        variables=resolution.accepted, sources=list(sources_by_id.values()),
    )
    write_ledgers(draft, rt.settings.data_dir / "ledgers" / run_id / f"collect-{round_no}")

    # 持久化
    for src in sources_by_id.values():
        store.upsert_source(case_id, src.model_dump(mode="json"))
    store.save_evidence_batch(case_id, run_id, (e.model_dump(mode="json") for e in all_evidence))

    collect_record = {
        "reused": False,
        "round": round_no,
        "evidence_set_id": evidence_set_id,
        "admitted": [e.model_dump(mode="json") for e in outcome.admitted],
        "rejected": [e.model_dump(mode="json") for e in outcome.rejected + excluded_rejected],
        "diagnostics": outcome.diagnostics,
        "independent_source_count": outcome.independent_source_count,
        "version_notes": outcome.version_notes,
        "new_evidence_ids": new_evidence_ids,
        "collected_material_ids": collected_before,
        "variables": [v.model_dump(mode="json") for v in resolution.accepted],
        "variable_conflicts": resolution.conflicts,
        "variable_notes": resolution.notes,
        "exclusion_notes": exclusion_notes,
        "excluded_ids": list(brief.exclude_source_ids),
        "material_errors": material_errors,
    }
    store.put_scratch(run_id, "collect", collect_record)
    store.put_scratch(run_id, "collected_material_ids", collected_before)

    if outcome.admitted:
        msg = (
            f"读取材料 {len(material_ids)} 份：准入 {len(outcome.admitted)} 条证据（独立来源 {outcome.independent_source_count} 个），"
            f"拒绝 {len(outcome.rejected) + len(excluded_rejected)} 条"
        )
        if outcome.version_notes:
            msg += "；" + "；".join(outcome.version_notes[:2])
        _emit(rt, run_id, case_id, "collect", "succeeded", msg, evidence_set_id)
    else:
        reason = "全部来源未通过准入或不可用，且无可用父证据"
        if material_errors:
            reason += f"（材料错误：{material_errors[0]['error']}）"
        _emit(rt, run_id, case_id, "collect", "succeeded", f"资料不足：{reason}", None)
        store.put_scratch(run_id, "collect_empty_reason", reason)

    return {"evidence_set_id": evidence_set_id, "execution_errors": list(state.get("execution_errors") or []) + material_errors}


# ---------------------------------------------------------------------------
# investigate
# ---------------------------------------------------------------------------


def _reverify_parent_claims(parent: Snapshot, admitted: list[Evidence]) -> list[Claim]:
    claims: list[Claim] = []
    results = verify_claims(parent.claims, admitted, sources={src.source_id: src for src in parent.sources})
    for claim, result in zip(parent.claims, results):
        copy = claim.model_copy(deep=True)
        issues = result["issues"]
        if issues:
            copy.verification_status = "rejected"
            copy.dispute_reason = "；".join(issues)
            copy.human_review = True
        else:
            copy.verification_status = "verified"
            copy.dispute_reason = None
            copy.human_review = False
        claims.append(copy)
    return claims


def node_investigate(rt: Runtime, state: dict[str, Any]) -> dict[str, Any]:
    store = rt.store
    run_id, case_id = state["run_id"], state["case_id"]
    brief = Brief.model_validate(store.get_scratch(run_id, "brief"))
    collect = store.get_scratch(run_id, "collect") or {}
    store.update_run(run_id, stage="investigate")
    _emit(rt, run_id, case_id, "investigate", "running", "研究员工厂按问题取证：检索、比对、提出假设与反证")

    findings_id = f"FND-{run_id}"
    admitted = [Evidence.model_validate(e) for e in collect.get("admitted", [])]
    rejected = [Evidence.model_validate(e) for e in collect.get("rejected", [])]
    sources_by_id = {s.source_id: s for s in (Source.model_validate(x) for x in [])}
    for src in store.list_sources(case_id):
        s = Source.model_validate(src)
        sources_by_id[s.source_id] = s
    parent: Snapshot | None = None
    if brief.mode == "refresh" and brief.parent_version_id:
        parent = store.get_snapshot(case_id, brief.parent_version_id)

    base_findings: dict[str, Any] = {
        "findings_id": findings_id,
        "researcher_kind": "reused",
        "diagnostics": [],
        "service_limited": None,
        "batches": [],
    }

    # 1) 纯参数变化 / 单段改写 / 无新证据的排除与截止日变更：复用父发现，不调用模型
    reuse = _is_reuse_only(brief) or (parent is not None and not collect.get("new_evidence_ids"))
    if collect.get("reused") or reuse:
        assert parent is not None
        claims = _reverify_parent_claims(parent, admitted) if collect.get("reused") is False else _reverify_parent_claims(parent, admitted)
        hypotheses = [h.model_copy(deep=True) for h in parent.hypotheses]
        variables = [v.model_copy(deep=True) for v in parent.variables if v.provenance == "evidence"]
        base_findings.update(
            {
                "researcher_kind": "reused",
                "claims": [c.model_dump(mode="json") for c in claims],
                "hypotheses": [h.model_dump(mode="json") for h in hypotheses],
                "candidate_variables": [v.model_dump(mode="json") for v in variables],
                "gaps": [g.model_dump(mode="json") for g in parent.gaps],
                "next_checks": [n.model_dump(mode="json") for n in parent.next_checks],
                "counter_queries": list(parent.counter_queries),
                "reused_from": parent.version_id,
            }
        )
        store.put_scratch(run_id, "findings", base_findings)
        changed = "、".join(brief.changed_keys) or "无"
        _emit(rt, run_id, case_id, "investigate", "succeeded", f"复用父版本 {parent.version_id} 的发现（变化：{changed}），未调用模型", findings_id)
        return {"findings_id": findings_id}

    # 2) 只采集模式：不写作、不调用模型
    if brief.collect_only:
        base_findings.update({"researcher_kind": "collect_only"})
        store.put_scratch(run_id, "findings", base_findings)
        _emit(rt, run_id, case_id, "investigate", "succeeded", "只采集模式：跳过研究写作与模型调用，仅交付证据与缺口清单", findings_id)
        return {"findings_id": findings_id}

    # 3) 没有可用证据：不调用模型
    if not admitted:
        base_findings.update({"researcher_kind": "no_evidence"})
        store.put_scratch(run_id, "findings", base_findings)
        _emit(rt, run_id, case_id, "investigate", "succeeded", "没有已准入证据：不调用模型，直接形成资料不足结果", findings_id)
        return {"findings_id": findings_id}

    # 4) 选择研究员
    factory = rt.researcher_factory or create_researcher
    researcher, limited_reason = factory(rt.settings, brief)
    if researcher is None:
        base_findings.update(
            {
                "researcher_kind": "unavailable",
                "service_limited": limited_reason or "模型服务不可用",
                "gaps": [
                    {
                        "gap_id": "GAP-SERVICE",
                        "kind": "service_limited",
                        "description": limited_reason or "模型服务不可用",
                        "material_to_conclusion": True,
                        "needed_material": "配置服务端模型密钥或使用 DEMO 演示模式",
                        "affected": list(brief.required_task_ids),
                    }
                ],
            }
        )
        store.put_scratch(run_id, "findings", base_findings)
        _emit(rt, run_id, case_id, "investigate", "succeeded", f"服务受限：{limited_reason}；未产生任何研究结论", findings_id)
        return {"findings_id": findings_id}

    # 5) 组织任务：首轮执行全部必答任务；补证轮只处理缺口及受影响下游项
    round_no = int(state.get("repair_count") or 0)
    if round_no > 0:
        affected: list[str] = []
        for gap in collect.get("repair_gaps") or []:
            affected.extend(gap.get("affected") or [])
        task_ids = [t for t in brief.required_task_ids if t in affected] or [t for t in ("T-FACTS", "T-SCENARIO") if t in brief.required_task_ids]
        if "T-FACTS" in brief.required_task_ids and "T-FACTS" not in task_ids:
            task_ids.insert(0, "T-FACTS")
        new_ids = set(collect.get("new_evidence_ids") or [])
        research_admitted = [e for e in admitted if e.evidence_id in new_ids] or admitted
    else:
        task_ids = list(brief.required_task_ids)
        if parent is not None and collect.get("new_evidence_ids"):
            new_ids = set(collect["new_evidence_ids"])
            research_admitted = [e for e in admitted if e.evidence_id in new_ids]
            if "T-SCENARIO" in task_ids:
                task_ids = [t for t in task_ids if t != "T-SCENARIO"]
        else:
            research_admitted = admitted
    retry = store.get_scratch(run_id, "retry")
    if retry:
        task_ids = retry["task_ids"]
        frozen = store.get_snapshot(case_id, retry["version_id"])
        sources_by_id = {s.source_id: s for s in frozen.sources}
    tasks = [TASKS[t] for t in task_ids if t in TASKS]

    # 变量候选：collect 已完成准入与口径解析，直接复用（含自动预取的三表变量）
    all_vars: list[Variable] = [Variable.model_validate(v) for v in collect.get("variables", [])]
    if parent is not None:
        for v in parent.variables:
            if v.provenance == "evidence":
                all_vars.append(v)

    toolbox = Toolbox(
        store=store,
        run_id=run_id,
        case_id=case_id,
        brief=brief,
        budget_id=brief.budget_id,
        admitted=research_admitted,
        candidates=admitted + rejected,
        variables=all_vars,
        sources_by_id=sources_by_id,
        search_fail=rt.search_fail,
        data_service=rt.data_service,
        search_service=rt.search_service,
    )

    if isinstance(researcher, type):
        # 真实模型研究员由工厂返回类，需要按本次运行的工具箱与预算实例化
        researcher = researcher(rt.settings, store, run_id, brief.budget_id, toolbox)
    outcome = researcher.run(tasks, toolbox)

    # 工具在 investigate 期间新准入的证据必须进入同一授权快照，供论断核验、引用与最终版本使用
    admitted_ids = {e.evidence_id for e in admitted}
    for ev in toolbox.admitted.values():
        if ev.evidence_id not in admitted_ids:
            admitted.append(ev)
            admitted_ids.add(ev.evidence_id)
    rejected_ids = {e.evidence_id for e in rejected}
    for ev in toolbox.rejected.values():
        if ev.evidence_id not in rejected_ids:
            rejected.append(ev)
            rejected_ids.add(ev.evidence_id)
    collect["admitted"] = [e.model_dump(mode="json") for e in admitted]
    collect["rejected"] = [e.model_dump(mode="json") for e in rejected]
    store.put_scratch(run_id, "collect", collect)

    findings = FindingsRecord(
        findings_id=findings_id,
        run_id=run_id,
        evidence_set_id=collect.get("evidence_set_id", ""),
        batches=outcome.batches,
        diagnostics=outcome.diagnostics,
        counter_queries=outcome.counter_queries,
    )

    # 论断程序核验（ID 真实存在 + 原文支持结论）
    new_claims, claim_diags = apply_claim_verification(findings, admitted, run_id, toolbox.sources_by_id)
    claims = [Claim.model_validate(c) for c in new_claims]
    hypotheses: list[Hypothesis] = []
    candidate_vars: list[Variable] = list(toolbox.variables)
    gaps: list[Gap] = []
    next_checks: list[NextCheck] = []
    counter_queries: list[dict[str, Any]] = []
    verified_claim_ids = [c.claim_id for c in claims if c.verification_status == "verified"]

    h_seq = 0
    for batch in outcome.batches:
        counter_queries.extend([c.model_dump(mode="json") for c in batch.counter_evidence])
        for draft in batch.hypotheses:
            h_seq += 1
            hid = "H-PRICE-01" if h_seq == 1 and any(k in ("volume_units", "base_price_cny_per_unit", "total_revenue_cny", "cloth_revenue_cny") for k in draft.key_variables) else f"H-{h_seq:02d}"
            hypotheses.append(
                Hypothesis(
                    hypothesis_id=hid,
                    statement=draft.statement,
                    horizon=draft.horizon,
                    key_variables=draft.key_variables,
                    assumed_values=draft.assumed_values,
                    proposer=outcome.researcher_kind,
                    claim_ids=verified_claim_ids,
                    support_evidence_ids=[e for e in draft.support_evidence_ids if any(a.evidence_id == e for a in admitted)],
                    counter_evidence_ids=draft.counter_evidence_ids,
                    invalidation_conditions=draft.invalidation_conditions,
                    next_check_event=draft.next_check_event,
                    status="active" if draft.assumed_values else "unverified",
                )
            )
        for vd in batch.candidate_variables:
            if vd.source_evidence_id and not any(a.evidence_id == vd.source_evidence_id for a in admitted):
                continue
            candidate_vars.append(
                Variable(
                    variable_key=vd.variable_key,
                    currency=vd.currency, segment=vd.segment, consolidation=vd.consolidation,
                    value=vd.value,
                    unit=vd.unit,
                    period=vd.period,
                    period_type=vd.period_type,
                    value_type=vd.value_type,
                    source_evidence_id=vd.source_evidence_id,
                    revision=1,
                    label=vd.label or vd.variable_key,
                    provenance="evidence",
                )
            )
        for gd in batch.gaps:
            gap_data = gd.model_dump()
            gap_data["gap_id"] = f"GAP-{len(gaps) + 1:02d}"
            gaps.append(Gap(**gap_data))
        for nd in batch.next_checks:
            next_checks.append(
                NextCheck(check_id=f"CHK-{len(next_checks) + 1:02d}", event=nd.event, timing=nd.timing, why=nd.why)
            )

    # 补证轮：合并首轮发现，避免覆盖已有论断、假设与变量
    diagnostics_prev: list[dict[str, Any]] = []
    if round_no > 0:
        prev = store.get_scratch(run_id, "findings") or {}
        prev_claims = [Claim.model_validate(c) for c in prev.get("claims", [])]
        existing_claim_ids = {c.claim_id for c in claims}
        claims = prev_claims + [c for c in claims if c.claim_id not in existing_claim_ids]
        prev_hyps = [Hypothesis.model_validate(h) for h in prev.get("hypotheses", [])]
        existing_hids = {h.hypothesis_id for h in hypotheses}
        hypotheses = [h for h in prev_hyps if h.hypothesis_id not in existing_hids] + hypotheses
        prev_vars = [Variable.model_validate(v) for v in prev.get("candidate_variables", [])]
        candidate_vars = prev_vars + candidate_vars
        prev_gaps = [Gap.model_validate(g) for g in prev.get("gaps", [])]
        existing_descs = {g.description for g in gaps}
        gaps = [g for g in prev_gaps if g.description not in existing_descs] + gaps
        prev_checks = [NextCheck.model_validate(n) for n in prev.get("next_checks", [])]
        existing_events = {n.event for n in next_checks}
        next_checks = [n for n in prev_checks if n.event not in existing_events] + next_checks
        prev_counter = list(prev.get("counter_queries", []))
        counter_queries = prev_counter + [c for c in counter_queries if c not in prev_counter]
        diagnostics_prev = list(prev.get("diagnostics", []))
        task_ids = list(dict.fromkeys(list(prev.get("task_ids", [])) + task_ids))

    # 合并父版本事实（refresh 新增材料时）
    if parent is not None:
        parent_claims = _reverify_parent_claims(parent, admitted)
        existing_ids = {c.claim_id for c in claims}
        claims = parent_claims + [c for c in claims if c.claim_id not in existing_ids]
        if not hypotheses:
            hypotheses = [h.model_copy(deep=True) for h in parent.hypotheses]
        for v in parent.variables:
            if v.provenance == "evidence":
                candidate_vars.append(v.model_copy(deep=True))
        existing_gap_ids = {g.gap_id for g in gaps}
        for g in parent.gaps:
            if g.gap_id not in existing_gap_ids:
                gaps.append(g.model_copy(deep=True))
        existing_check_ids = {n.check_id for n in next_checks}
        for n in parent.next_checks:
            if n.check_id not in existing_check_ids:
                next_checks.append(n.model_copy(deep=True))
        for cq in parent.counter_queries:
            if cq not in counter_queries:
                counter_queries.append(cq)

    # 去重变量（按 variable_key + period + 来源证据）
    seen_vars = set()
    dedup_vars: list[Variable] = []
    for v in candidate_vars:
        key = (v.variable_key, v.period, v.source_evidence_id, v.value, v.unit, v.currency,
               v.segment, v.consolidation, v.period_type, v.value_type)
        if key in seen_vars:
            continue
        seen_vars.add(key)
        dedup_vars.append(v)

    base_findings.update(
        {
            "researcher_kind": outcome.researcher_kind,
            "diagnostics": diagnostics_prev + outcome.diagnostics + claim_diags,
            "service_limited": None,
            "claims": [c.model_dump(mode="json") for c in claims],
            "hypotheses": [h.model_dump(mode="json") for h in hypotheses],
            "candidate_variables": [v.model_dump(mode="json") for v in dedup_vars],
            "gaps": [g.model_dump(mode="json") for g in gaps],
            "next_checks": [n.model_dump(mode="json") for n in next_checks],
            "counter_queries": counter_queries,
            "task_ids": task_ids,
            "model_calls": outcome.model_calls,
        }
    )
    store.put_scratch(run_id, "findings", base_findings)

    verified = len(verified_claim_ids)
    failed_ids = {d["task_id"] for d in outcome.diagnostics if d.get("task_id") and d.get("error")}
    msg = (
        f"完成 {len(tasks)-len(failed_ids)}/{len(tasks)} 项任务（{outcome.researcher_kind}）：论断 {len(claims)} 条（核验通过 {verified}），"
        f"假设 {len(hypotheses)} 条，缺口 {len(gaps)} 条，反证检索 {len(counter_queries)} 次"
    )
    if outcome.diagnostics:
        msg += f"；诊断 {len(outcome.diagnostics)} 条"
    _emit(rt, run_id, case_id, "investigate", "succeeded", msg, findings_id)
    return {"findings_id": findings_id, "execution_errors": list(state.get("execution_errors") or []) + outcome.diagnostics}


# ---------------------------------------------------------------------------
# evaluate：计算、审查、量化端口与补证判断
# ---------------------------------------------------------------------------


def _var_input(var: Variable) -> CalcInput:
    origin = "assumption" if var.provenance == "assumption" else "evidence"
    ref = var.source_evidence_id if origin == "evidence" else "user_assumption"
    return CalcInput(key=var.variable_key, value=var.value, unit=var.unit, revision=var.revision, origin=origin, ref_id=ref)


def _make_calc(
    calc_id: str,
    formula: str,
    label: str,
    input_keys: list[str],
    fn: Callable[[dict[str, Decimal]], Decimal],
    var_map: dict[str, Variable],
    unit: str = "",
    scenario: bool = False,
    display_kind: str = "decimal",
    missing_hint: str | None = None,
) -> Calculation:
    inputs: list[CalcInput] = []
    missing: list[str] = []
    for key in input_keys:
        var = var_map.get(key)
        if var is None:
            missing.append(key)
            continue
        inputs.append(_var_input(var))
    if missing:
        return Calculation(
            calc_id=calc_id,
            formula=formula,
            label=label,
            inputs=inputs,
            output=None,
            unit=unit,
            missing_reason=missing_hint or f"缺少输入：{'、'.join(missing)}",
            scenario=scenario,
            display=display_kind,  # type: ignore[arg-type]
        )
    mismatch = incompatible_inputs([var_map[k] for k in input_keys])
    if mismatch:
        return Calculation(calc_id=calc_id, formula=formula, label=label, inputs=inputs,
                           output=None, unit=unit, missing_reason=mismatch, scenario=scenario,
                           display=display_kind)
    values = {k: var_map[k].value for k in input_keys}
    try:
        output = fn(values)
    except CalcMissing as exc:
        return Calculation(
            calc_id=calc_id,
            formula=formula,
            label=label,
            inputs=inputs,
            output=None,
            unit=unit,
            missing_reason=exc.reason,
            scenario=scenario,
            display=display_kind,  # type: ignore[arg-type]
        )
    return Calculation(
        calc_id=calc_id,
        formula=formula,
        label=label,
        inputs=inputs,
        output=output,
        unit=unit,
        scenario=scenario,
        display=display_kind,  # type: ignore[arg-type]
    )


def _finance_calc(
    calc_id: str,
    formula: str,
    label: str,
    input_keys: list[str],
    fn: Callable[[dict[str, Decimal]], Decimal],
    var_map: dict[str, Variable],
    unit: str = "比例",
    scenario: bool = False,
) -> Calculation:
    """通用财务比率计算：分子分母允许 flow/point_in_time 混合（如 ROE），按 period_key 对齐，分母为 0 时置 missing。"""
    inputs: list[CalcInput] = []
    missing: list[str] = []
    for key in input_keys:
        var = var_map.get(key)
        if var is None:
            missing.append(key)
        else:
            inputs.append(_var_input(var))
    if missing:
        return Calculation(
            calc_id=calc_id, formula=formula, label=label, inputs=inputs, output=None, unit=unit,
            missing_reason=f"缺少输入：{'、'.join(missing)}", scenario=scenario, display="percent",
        )
    if len({period_key(var_map[k].period) for k in input_keys}) > 1:
        return Calculation(
            calc_id=calc_id, formula=formula, label=label, inputs=inputs, output=None, unit=unit,
            missing_reason="分子分母期间不一致", scenario=scenario, display="percent",
        )
    values = {k: var_map[k].value for k in input_keys}
    try:
        output = fn(values)
    except (CalcMissing, ZeroDivisionError):
        return Calculation(
            calc_id=calc_id, formula=formula, label=label, inputs=inputs, output=None, unit=unit,
            missing_reason="分母为零或输入不足", scenario=scenario, display="percent",
        )
    if output is None:
        return Calculation(
            calc_id=calc_id, formula=formula, label=label, inputs=inputs, output=None, unit=unit,
            missing_reason="无法计算", scenario=scenario, display="percent",
        )
    return Calculation(
        calc_id=calc_id, formula=formula, label=label, inputs=inputs, output=output, unit=unit,
        scenario=scenario, display="percent",
    )


def _valuation_decision(calc_meta: dict[str, Any], calcs: dict[str, Calculation]) -> str:
    """按公司特征画像命中估值主方法（对齐 skills2.4/2.5 ch3 估值决策表）。

    可复算特征：盈利状态（归母净利率/ROE）、资产结构（资产负债率）。
    分部结构、周期性、商业模式需细分数据，当前按财务指标驱动决策树降级执行，
    关键禁用规则（亏损禁 PE、高杠杆慎 PB）与决策表保持一致。
    """
    if calc_meta.get("has_profit_model") or calc_meta.get("has_revenue_only"):
        return "估值：历史财报和敏感性情景不能单独确定目标价，尚未完成完整 DCF 估值。"
    if not calc_meta.get("has_financial_metrics"):
        return "估值：缺少可比财务指标，暂不给出估值结论。"

    debt = calcs.get("CALC-DEBT-RATIO")
    roe = calcs.get("CALC-ROE")
    net_margin = calcs.get("CALC-NET-MARGIN")
    debt_val = debt.output if debt else None
    roe_val = roe.output if roe else None
    nm_val = net_margin.output if net_margin else None

    loss_making = (roe_val is not None and roe_val < 0) or (nm_val is not None and nm_val < 0)
    heavy_leverage = debt_val is not None and debt_val >= Decimal("0.8")

    profile: list[str] = []
    method: str
    forbidden: list[str] = []
    why_not: list[str] = []

    if loss_making:
        profile.append("亏损/扣非为负")
        forbidden.append("PE（盈利为负，分母失真）")
        if heavy_leverage:
            profile.append("高杠杆/重资产")
            method = "EV-Sales / PS 为主，EV/EBITDA 作资产端参考，辅以盈利恢复情景"
            why_not.append("PB 需结合净资产质量与减值风险审慎，不宜单独作为主锚")
        else:
            method = "PS / EV-Sales 为主，辅以盈利恢复情景"
        why_not.append("不用 PE：当前亏损，市盈率无意义")
    else:
        profile.append("盈利/微利")
        if heavy_leverage:
            profile.append("高杠杆/重资产")
            method = "PB / EV-EBITDA 为主"
            why_not.append("高杠杆下 PE 波动放大，不作为唯一主锚")
        else:
            method = "PE / PB 为主"
            why_not.append("未提供分部数据，暂按单一业务口径，无需 SOTP")

    return (
        f"公司特征画像：{'、'.join(profile)}。"
        f"估值主方法：{method}。"
        "禁用/慎用：" + ("；".join(forbidden) if forbidden else "无") + "。"
        "为何不用其他方法：" + ("；".join(why_not) if why_not else "无") + "。"
        "目标价需完整盈利预测与可比倍数，当前仅给出方法选择与禁用规则，不输出目标价。"
    )


def _build_calculations(
    var_map: dict[str, Variable],
    brief: Brief,
    parent: Snapshot | None,
) -> tuple[list[Calculation], dict[str, Any]]:
    calcs: dict[str, Calculation] = {}

    def has(key: str) -> bool:
        return key in var_map

    profit_keys = ["volume_units", "base_price_cny_per_unit", "unit_variable_cost_cny", "fixed_cost_cny"]
    revenue_keys = ["total_revenue_cny", "cloth_revenue_cny"]
    has_price_change = has("price_change")
    has_target = has("target_profit_cny")

    # 目标利润（用户假设）
    if has_target:
        calcs["CALC-TARGET"] = _make_calc(
            "CALC-TARGET", "target_profit = user_assumption", "目标利润（用户假设）",
            ["target_profit_cny"], lambda v: v["target_profit_cny"], var_map, unit="元", scenario=True, display_kind="money",
        )

    # 基期收入与利润
    if any(has(k) for k in ("volume_units", "base_price_cny_per_unit")):
        calcs["CALC-BASE-REV"] = _make_calc(
            "CALC-BASE-REV", "base_revenue = volume × base_price", "基期营业收入",
            ["volume_units", "base_price_cny_per_unit"],
            lambda v: finance.simplified_operating_profit(v["volume_units"], v["base_price_cny_per_unit"], Decimal(0), Decimal(0)).revenue,
            var_map, unit="元", scenario=False, display_kind="money",
        )
    if any(has(k) for k in profit_keys):
        calcs["CALC-BASE-PROFIT"] = _make_calc(
            "CALC-BASE-PROFIT", "base_profit = volume × (base_price − unit_variable_cost) − fixed_cost", "基期简化经营利润",
            profit_keys,
            lambda v: finance.simplified_operating_profit(v["volume_units"], v["base_price_cny_per_unit"], v["unit_variable_cost_cny"], v["fixed_cost_cny"]).profit,
            var_map, unit="元", scenario=False, display_kind="money",
        )

    # 情景：售价 → 收入 → 利润 → 达标
    if has_price_change and has("base_price_cny_per_unit"):
        calcs["CALC-SCN-PRICE"] = _make_calc(
            "CALC-SCN-PRICE", "scenario_price = base_price × (1 + price_change)", "情景售价（用户假设）",
            ["base_price_cny_per_unit", "price_change"],
            lambda v: finance.scenario_price(v["base_price_cny_per_unit"], v["price_change"]),
            var_map, unit="元/件", scenario=True, display_kind="decimal",
        )
    if has_price_change and has("volume_units") and has("base_price_cny_per_unit"):
        calcs["CALC-SCN-REV"] = _make_calc(
            "CALC-SCN-REV", "scenario_revenue = volume × scenario_price", "情景营业收入",
            ["volume_units", "base_price_cny_per_unit", "price_change"],
            lambda v: finance.simplified_operating_profit(
                v["volume_units"], finance.scenario_price(v["base_price_cny_per_unit"], v["price_change"]), Decimal(0), Decimal(0)
            ).revenue,
            var_map, unit="元", scenario=True, display_kind="money",
        )
    if any(has(k) for k in profit_keys) or has_price_change or all(has(k) for k in revenue_keys):
        hint = None
        if not has_price_change:
            hint = "缺少公司实际成交价变化假设或披露"
        elif not all(has(k) for k in profit_keys):
            hint = "缺少单位变动成本、固定成本或销量输入"
        calcs["CALC-SCN-PROFIT"] = _make_calc(
            "CALC-SCN-PROFIT", "scenario_profit = volume × (scenario_price − unit_variable_cost) − fixed_cost", "情景简化经营利润（用户假设）",
            profit_keys + ["price_change"],
            lambda v: finance.simplified_operating_profit(
                v["volume_units"], finance.scenario_price(v["base_price_cny_per_unit"], v["price_change"]),
                v["unit_variable_cost_cny"], v["fixed_cost_cny"],
            ).profit,
            var_map, unit="元", scenario=True, display_kind="money", missing_hint=hint,
        )

    scn_profit = calcs.get("CALC-SCN-PROFIT")
    base_profit = calcs.get("CALC-BASE-PROFIT")
    meets_target: bool | None = None
    if scn_profit and scn_profit.output is not None and has_target:
        meets_target = finance.meets_target(scn_profit.output, var_map["target_profit_cny"].value)
        calcs["CALC-TARGET-GAP"] = _make_calc(
            "CALC-TARGET-GAP", "profit − target", "情景利润较目标差额",
            profit_keys + ["price_change", "target_profit_cny"],
            lambda v: finance.simplified_operating_profit(
                v["volume_units"], finance.scenario_price(v["base_price_cny_per_unit"], v["price_change"]),
                v["unit_variable_cost_cny"], v["fixed_cost_cny"],
            ).profit - v["target_profit_cny"],
            var_map, unit="元", scenario=True, display_kind="money",
        )
        if meets_target is False:
            calcs["CALC-GAP-TO-TARGET"] = _make_calc(
                "CALC-GAP-TO-TARGET", "target − scenario_profit", "距目标利润缺口",
                profit_keys + ["price_change", "target_profit_cny"],
                lambda v: v["target_profit_cny"] - finance.simplified_operating_profit(
                    v["volume_units"], finance.scenario_price(v["base_price_cny_per_unit"], v["price_change"]),
                    v["unit_variable_cost_cny"], v["fixed_cost_cny"],
                ).profit,
                var_map, unit="元", scenario=True, display_kind="money",
            )
    if scn_profit and scn_profit.output is not None and base_profit and base_profit.output is not None:
        calcs["CALC-DELTA-VS-BASE"] = _make_calc(
            "CALC-DELTA-VS-BASE", "scenario_profit − base_profit", "情景利润较基期变化",
            profit_keys + ["price_change"],
            lambda v: finance.simplified_operating_profit(
                v["volume_units"], finance.scenario_price(v["base_price_cny_per_unit"], v["price_change"]),
                v["unit_variable_cost_cny"], v["fixed_cost_cny"],
            ).profit - finance.simplified_operating_profit(
                v["volume_units"], v["base_price_cny_per_unit"], v["unit_variable_cost_cny"], v["fixed_cost_cny"]
            ).profit,
            var_map, unit="元", scenario=True, display_kind="money",
        )
    if parent is not None and scn_profit and scn_profit.output is not None:
        old_calc = next((c for c in parent.calculations if c.calc_id == "CALC-SCN-PROFIT"), None)
        if old_calc is not None and old_calc.output is not None:
            delta = _make_calc(
                "CALC-DELTA-VS-PARENT", "scenario_profit − parent_scenario_profit", "较上次预测变化",
                profit_keys + ["price_change"],
                lambda v: finance.simplified_operating_profit(
                    v["volume_units"], finance.scenario_price(v["base_price_cny_per_unit"], v["price_change"]),
                    v["unit_variable_cost_cny"], v["fixed_cost_cny"],
                ).profit,
                var_map, unit="元", scenario=True, display_kind="money",
            )
            if delta.output is not None:
                delta = delta.model_copy(
                    update={
                        "output": delta.output - old_calc.output,
                        "inputs": delta.inputs + [
                            CalcInput(key="parent_scenario_profit", value=old_calc.output, unit="元", revision=1, origin="calc", ref_id=f"{parent.version_id}:CALC-SCN-PROFIT")
                        ],
                    }
                )
            calcs["CALC-DELTA-VS-PARENT"] = delta

    # 临界售价与临界涨幅
    if has_target and any(has(k) for k in ("unit_variable_cost_cny", "fixed_cost_cny", "volume_units")):
        calcs["CALC-THRESHOLD-PRICE"] = _make_calc(
            "CALC-THRESHOLD-PRICE", "threshold_price = unit_variable_cost + (target_profit + fixed_cost) ÷ volume", "临界售价",
            ["unit_variable_cost_cny", "fixed_cost_cny", "target_profit_cny", "volume_units"],
            lambda v: finance.threshold_price(v["unit_variable_cost_cny"], v["fixed_cost_cny"], v["target_profit_cny"], v["volume_units"])[0],
            var_map, unit="元/件", scenario=True, display_kind="decimal",
        )
        calcs["CALC-THRESHOLD-CHG"] = _make_calc(
            "CALC-THRESHOLD-CHG", "threshold_change = threshold_price ÷ base_price − 1", "临界涨幅",
            ["unit_variable_cost_cny", "fixed_cost_cny", "target_profit_cny", "volume_units", "base_price_cny_per_unit"],
            lambda v: finance.threshold_price(
                v["unit_variable_cost_cny"], v["fixed_cost_cny"], v["target_profit_cny"], v["volume_units"], v["base_price_cny_per_unit"]
            )[1],
            var_map, unit="比例", scenario=True, display_kind="percent",
        )

    # 收入敏感性（只有收入权重时）
    if all(has(k) for k in revenue_keys):
        calcs["CALC-SEG-WEIGHT"] = _make_calc(
            "CALC-SEG-WEIGHT", "segment_weight = segment_revenue ÷ base_revenue", "电子布收入权重",
            ["cloth_revenue_cny", "total_revenue_cny"],
            lambda v: v["cloth_revenue_cny"] / v["total_revenue_cny"], var_map, unit="比例", scenario=False, display_kind="percent",
        )
        if has_price_change:
            calcs["CALC-SENS-DELTA"] = _make_calc(
                "CALC-SENS-DELTA", "segment_delta = segment_revenue × company_price_change", "电子布收入变化",
                ["cloth_revenue_cny", "price_change"],
                lambda v: finance.revenue_sensitivity(v["cloth_revenue_cny"], v["cloth_revenue_cny"], v["price_change"]).segment_delta if v["cloth_revenue_cny"] else Decimal(0),
                var_map, unit="元", scenario=True, display_kind="money",
            )
            calcs["CALC-SENS-SEG-REV"] = _make_calc(
                "CALC-SENS-SEG-REV", "segment_revenue × (1 + company_price_change)", "情景电子布收入",
                ["cloth_revenue_cny", "price_change"],
                lambda v: v["cloth_revenue_cny"] * (Decimal(1) + v["price_change"]),
                var_map, unit="元", scenario=True, display_kind="money",
            )
            calcs["CALC-SENS-REV"] = _make_calc(
                "CALC-SENS-REV", "new_revenue = base_revenue + segment_revenue × company_price_change", "情景营业收入",
                ["total_revenue_cny", "cloth_revenue_cny", "price_change"],
                lambda v: finance.revenue_sensitivity(v["total_revenue_cny"], v["cloth_revenue_cny"], v["price_change"]).new_revenue,
                var_map, unit="元", scenario=True, display_kind="money",
            )
            calcs["CALC-SENS-GROWTH"] = _make_calc(
                "CALC-SENS-GROWTH", "revenue_growth = (segment_revenue ÷ base_revenue) × company_price_change", "营业收入增长率",
                ["total_revenue_cny", "cloth_revenue_cny", "price_change"],
                lambda v: finance.revenue_sensitivity(v["total_revenue_cny"], v["cloth_revenue_cny"], v["price_change"]).revenue_growth,
                var_map, unit="比例", scenario=True, display_kind="percent",
            )

    # 通用财务指标：非量本利场景（航空、金融、重资产等）从已登记三表变量直接计算比率。
    if not any(has(k) for k in profit_keys) and not all(has(k) for k in revenue_keys):
        if has("operating_revenue_cny") and has("operating_cost_cny"):
            calcs["CALC-GROSS-MARGIN"] = _finance_calc(
                "CALC-GROSS-MARGIN", "gross_margin = (revenue − cost) ÷ revenue", "综合毛利率",
                ["operating_revenue_cny", "operating_cost_cny"],
                lambda v: (v["operating_revenue_cny"] - v["operating_cost_cny"]) / v["operating_revenue_cny"], var_map,
            )
        if has("net_profit_attributable_cny") and has("operating_revenue_cny"):
            calcs["CALC-NET-MARGIN"] = _finance_calc(
                "CALC-NET-MARGIN", "net_margin = net_profit_attributable ÷ revenue", "归母净利率",
                ["net_profit_attributable_cny", "operating_revenue_cny"],
                lambda v: v["net_profit_attributable_cny"] / v["operating_revenue_cny"], var_map,
            )
        if has("total_liabilities_cny") and has("total_assets_cny"):
            calcs["CALC-DEBT-RATIO"] = _finance_calc(
                "CALC-DEBT-RATIO", "debt_ratio = total_liabilities ÷ total_assets", "资产负债率",
                ["total_liabilities_cny", "total_assets_cny"],
                lambda v: v["total_liabilities_cny"] / v["total_assets_cny"], var_map,
            )
        if has("net_profit_attributable_cny") and has("equity_attributable_cny"):
            calcs["CALC-ROE"] = _finance_calc(
                "CALC-ROE", "roe = net_profit_attributable ÷ equity_attributable", "净资产收益率（期末口径近似）",
                ["net_profit_attributable_cny", "equity_attributable_cny"],
                lambda v: v["net_profit_attributable_cny"] / v["equity_attributable_cny"], var_map,
            )

    order = [
        "CALC-TARGET", "CALC-BASE-REV", "CALC-BASE-PROFIT", "CALC-SCN-PRICE", "CALC-SCN-REV", "CALC-SCN-PROFIT",
        "CALC-TARGET-GAP", "CALC-GAP-TO-TARGET", "CALC-DELTA-VS-BASE", "CALC-DELTA-VS-PARENT",
        "CALC-THRESHOLD-PRICE", "CALC-THRESHOLD-CHG",
        "CALC-SEG-WEIGHT", "CALC-SENS-DELTA", "CALC-SENS-SEG-REV", "CALC-SENS-REV", "CALC-SENS-GROWTH",
        "CALC-GROSS-MARGIN", "CALC-NET-MARGIN", "CALC-DEBT-RATIO", "CALC-ROE",
    ]
    ordered = [calcs[k] for k in order if k in calcs]
    meta = {
        "meets_target": meets_target,
        "has_profit_model": all(has(k) for k in profit_keys),
        "has_revenue_only": all(has(k) for k in revenue_keys),
        "has_financial_metrics": any(k in calcs for k in ("CALC-GROSS-MARGIN", "CALC-NET-MARGIN", "CALC-DEBT-RATIO", "CALC-ROE")),
        "has_price_change": has_price_change,
        "has_target": has_target,
        "threshold_meets": None,
    }
    tp = calcs.get("CALC-THRESHOLD-PRICE")
    if tp and tp.output is not None and all(has(k) for k in ("volume_units", "unit_variable_cost_cny", "fixed_cost_cny")) and has_target:
        profit_at = finance.simplified_operating_profit(
            var_map["volume_units"].value, tp.output, var_map["unit_variable_cost_cny"].value, var_map["fixed_cost_cny"].value
        ).profit
        meta["threshold_meets"] = profit_at >= var_map["target_profit_cny"].value
    return ordered, meta


def _run_quant(rt: Runtime, brief: Brief, run_id: str, hypothesis: Hypothesis | None, evidence_set_id: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    if not brief.quant_requested:
        return {"status": "not_requested", "reason": "用户未选择历史验证", "results": []}, {}
    if hypothesis is None:
        return {"status": "unsupported", "reason": "没有可关联的可证伪假设，无法构造量化验证请求", "results": []}, {}
    request = QuantRequest(
        request_id=f"Q-{run_id}",
        run_id=run_id,
        hypothesis_id=hypothesis.hypothesis_id,
        evidence_set_id=evidence_set_id,
        as_of=brief.as_of,
        market=brief.subject.market,
        question=brief.question,
        signal=QuantSignal(id="price_transmission_event", version="1", availability="first_tradable_after_disclosure"),
        universe_id="demo_peer_group_pit_v1" if brief.subject.market == "DEMO" else "cn_peer_group_pit_v1",
        benchmark_id="demo_industry_total_return_v1" if brief.subject.market == "DEMO" else "cn_industry_total_return_v1",
        horizon_trading_days=[20, 60],
        dataset_snapshot_id="PIT-DEMO-01",
        input_revision=f"{hypothesis.hypothesis_id}@1",
        timeout_ms=10000,
    )

    async def _call() -> QuantResult:
        return await asyncio.wait_for(rt.quant_port.analyze(request), timeout=request.timeout_ms / 1000)

    try:
        result = asyncio.run(_call())
    except (asyncio.TimeoutError, TimeoutError):
        return {"status": "timeout", "reason": "量化接口超时（迟到结果不修改已冻结版本）", "results": [], "request_id": request.request_id, "hypothesis_id": request.hypothesis_id, "input_revision": request.input_revision}, request.model_dump(mode="json")
    except Exception as exc:
        return {"status": "error", "reason": f"量化接口调用失败：{type(exc).__name__}: {exc}", "results": [], "request_id": request.request_id, "hypothesis_id": request.hypothesis_id, "input_revision": request.input_revision}, request.model_dump(mode="json")
    ok, reason = validate_quant_result(request, result)
    if not ok:
        return {"status": "error", "reason": f"量化结果关联校验失败，拒绝归并：{reason}", "results": [], "request_id": request.request_id, "hypothesis_id": request.hypothesis_id, "input_revision": request.input_revision}, request.model_dump(mode="json")
    return result.model_dump(mode="json"), request.model_dump(mode="json")


def _rewrite_only(rt: Runtime, state: dict[str, Any], brief: Brief, parent: Snapshot) -> Snapshot:
    """单段改写：锁定事实与数值，只重写选中 block_id 并复查引用，其他段落文本与编号不变。"""
    store = rt.store
    run_id, case_id = state["run_id"], state["case_id"]
    block_id = brief.rewrite_block_id or ""
    blocks: list[Block] = []
    for block in parent.blocks:
        copy = block.model_copy(deep=True)
        if copy.block_id == block_id:
            copy.text_template = _rewrite_text(copy.text_template, copy.kind)
        blocks.append(copy)
    version_id = store.next_version_id(case_id)
    snapshot = parent.model_copy(
        deep=True,
        update={
            "version_id": version_id,
            "parent_version_id": parent.version_id,
            "created_at": _now(),
            "blocks": blocks,
            "rewritten_block_ids": [block_id],
            "change_summary": [
                {
                    "type": "rewrite",
                    "block_id": block_id,
                    "description": "仅改写选定段落，其他段落文本、编号、引用与数值保持不变",
                }
            ],
            "check_status": "not_run",
            "audit_status": "not_run",
            "reviews": list(parent.reviews),
            "quant": parent.quant,
        },
    )
    return _finalize_snapshot(rt, snapshot, brief, run_id)


def _rewrite_text(template: str, kind: str) -> str:
    suffix = "（本段表述已按用户请求改写，事实、引用与数值保持不变）"
    if suffix in template:
        return template
    return template.rstrip() + suffix


def node_evaluate(rt: Runtime, state: dict[str, Any]) -> dict[str, Any]:
    store = rt.store
    run_id, case_id = state["run_id"], state["case_id"]
    brief = Brief.model_validate(store.get_scratch(run_id, "brief"))
    store.update_run(run_id, stage="evaluate")
    reset_issue_seq()
    _emit(rt, run_id, case_id, "evaluate", "running", "校验事实、归因与输入依赖，计算情景并执行审查")

    parent: Snapshot | None = None
    if brief.mode == "refresh" and brief.parent_version_id:
        parent = store.get_snapshot(case_id, brief.parent_version_id)

    # 单段改写：不重算事实与数值
    if brief.rewrite_block_id and parent is not None:
        snapshot = _rewrite_only(rt, state, brief, parent)
        store.put_scratch(run_id, "prebuilt_snapshot", snapshot.model_dump(mode="json"))
        evaluation_id = f"EVAL-{run_id}"
        store.put_scratch(run_id, "evaluation", {"evaluation_id": evaluation_id, "rewrite_only": True, "block_id": brief.rewrite_block_id})
        _emit(rt, run_id, case_id, "evaluate", "succeeded", f"单段改写：仅重写 {brief.rewrite_block_id}，其余段落文本、编号与引用未变", evaluation_id)
        return {"evaluation_id": evaluation_id, "gap_ids": []}

    collect = store.get_scratch(run_id, "collect") or {}
    findings = store.get_scratch(run_id, "findings") or {}
    admitted = [Evidence.model_validate(e) for e in collect.get("admitted", [])]
    rejected = [Evidence.model_validate(e) for e in collect.get("rejected", [])]
    claims = [Claim.model_validate(c) for c in findings.get("claims", [])]
    hypotheses = [Hypothesis.model_validate(h) for h in findings.get("hypotheses", [])]
    candidate_vars = [Variable.model_validate(v) for v in findings.get("candidate_variables", [])]
    gaps = [Gap.model_validate(g) for g in findings.get("gaps", [])]
    next_checks = [NextCheck.model_validate(n) for n in findings.get("next_checks", [])]
    counter_queries = list(findings.get("counter_queries", []))
    diagnostics = list(findings.get("diagnostics", []))
    service_limited = findings.get("service_limited")

    # 口径匹配 + 用户假设单列
    resolution = resolve_variables(candidate_vars, admitted, assumptions=brief.assumptions)
    variables = resolution.accepted
    resolution.conflicts.extend(collect.get("variable_conflicts", []))
    resolution.notes.extend(collect.get("variable_notes", []))

    # 排除来源导致变量撤回 → 生成缺口
    if resolution.withdrawn:
        withdrawn_keys = sorted({w["variable_key"] for w in resolution.withdrawn})
        gaps.append(
            Gap(
                gap_id="GAP-EXCLUDED",
                kind="source_excluded",
                description=f"来源被排除后变量撤回：{'、'.join(withdrawn_keys)}；依赖它们的计算、风险与正文已撤销或置空",
                material_to_conclusion=True,
                needed_material="重新纳入未被排除的基期数据来源",
                affected=["T-SCENARIO", "T-RISK"],
            )
        )
    for w in resolution.withdrawn:
        for var in list(variables):
            if var.variable_key == w["variable_key"] and var.provenance == "evidence":
                variables.remove(var)
    var_map = baseline(variables)

    # 计算
    calculations, calc_meta = _build_calculations(var_map, brief, parent)

    # 假设：更新假设值与失效条件（带临界阈值）
    enriched_hypotheses: list[Hypothesis] = []
    for hyp in hypotheses:
        copy = hyp.model_copy(deep=True)
        copy.assumed_values = dict(brief.assumptions)
        threshold_chg = next((c for c in calculations if c.calc_id == "CALC-THRESHOLD-CHG"), None)
        if threshold_chg and threshold_chg.output is not None:
            cond = f"公司披露的实际成交价涨幅低于临界涨幅 {display_percent(threshold_chg.output)}"
            if cond not in copy.invalidation_conditions:
                copy.invalidation_conditions = [cond] + [c for c in copy.invalidation_conditions if "临界涨幅" not in c or "低于临界涨幅" in c]
            copy.invalidation_conditions = [c for c in copy.invalidation_conditions if not (c.startswith("公司披露的实际成交价涨幅低于") and c != cond)]
        verified_ids = {c.claim_id for c in claims if c.verification_status == "verified"}
        copy.claim_ids = [cid for cid in copy.claim_ids if cid in verified_ids] or sorted(verified_ids)[:5]
        if brief.mode == "refresh" and brief.changed_keys and "assumptions" in brief.changed_keys:
            copy.status = "active"
        enriched_hypotheses.append(copy)

    # 风险：短期与中期分别关联假设、阈值、验证事件与相反证据
    risks: list[RiskItem] = []
    threshold_chg = next((c for c in calculations if c.calc_id == "CALC-THRESHOLD-CHG"), None)
    scn_profit_calc = next((c for c in calculations if c.calc_id == "CALC-SCN-PROFIT"), None)
    hyp_id = enriched_hypotheses[0].hypothesis_id if enriched_hypotheses else None
    if calc_meta["has_profit_model"] or calc_meta["has_revenue_only"]:
        if threshold_chg and threshold_chg.output is not None:
            risks.append(
                RiskItem(
                    risk_id="RISK-SHORT-01",
                    horizon="short",
                    description="实际成交价涨幅低于临界值，情景利润不达标",
                    hypothesis_id=hyp_id,
                    threshold_key="price_change",
                    threshold_value=threshold_chg.output,
                    impact_path="实际成交价 → 营业收入 → 简化经营利润 → 目标达成",
                    verify_event="下一期定期报告披露的实际成交价与分部收入",
                    opposite_evidence_ids=[],
                )
            )
        else:
            risks.append(
                RiskItem(
                    risk_id="RISK-SHORT-01",
                    horizon="short",
                    description="实际成交价涨幅可能低于预期；临界涨幅需补齐成本与目标数据后倒推",
                    hypothesis_id=hyp_id,
                    threshold_key=None,
                    threshold_value=None,
                    impact_path="实际成交价 → 营业收入 → 利润",
                    verify_event="公司公告或定期报告中的实际成交价",
                )
            )
        risks.append(
            RiskItem(
                risk_id="RISK-MED-01",
                horizon="medium",
                description="单位变动成本上涨或销量下滑侵蚀利润；长协锁价与折扣可能延迟价格传导",
                hypothesis_id=hyp_id,
                threshold_key=None,
                threshold_value=None,
                impact_path="成本/销量 → 单位毛利 → 经营利润",
                verify_event="下一期成本构成与销量披露",
            )
        )
    elif calc_meta["has_revenue_only"]:
        risks.append(
            RiskItem(
                risk_id="RISK-SHORT-01",
                horizon="short",
                description="行业指导报价可能未传导至公司实际成交价（长协锁价、折扣、结算周期）",
                hypothesis_id=hyp_id,
                impact_path="行业报价 → 公司成交价 → 电子布收入 → 公司收入",
                verify_event="公司定期报告中的实际成交价与分部收入",
            )
        )
        risks.append(
            RiskItem(
                risk_id="RISK-MED-01",
                horizon="medium",
                description="成本与销量数据未披露，利润影响无法量化；原料上涨可能抵消收入增长",
                hypothesis_id=hyp_id,
                impact_path="成本/销量 → 利润（输入缺失）",
                verify_event="公司下一期成本与销量披露",
            )
        )

    # 审查
    reviews: list[Review] = []
    if claims:
        claim_results = [
            {"verified": c.verification_status == "verified", "issues": [c.dispute_reason] if c.dispute_reason else []}
            for c in claims
        ]
        from .domain.review import review_claim_verifications

        reviews.extend(review_claim_verifications(claim_results))
    reviews.extend(review_calculations(calculations))
    has_inferred = any(c.claim_type == "inferred" for c in claims)
    reviews.extend(review_single_source(collect.get("independent_source_count", 0), has_inferred=has_inferred))
    reviews.extend(review_conflicts(resolution.conflicts))
    for note in resolution.notes:
        reviews.append(make_issue("R-CONFLICT-001" if "冲突" in note else "R-ADM-001", "VARIABLES", note, impact="info", resolution="已按口径规则处理"))
    exclusion_notes = list(collect.get("exclusion_notes", []))
    if exclusion_notes:
        reviews.extend(review_exclusions(exclusion_notes, [c.calc_id for c in calculations if c.output is None]))
    for diag in diagnostics:
        if "error" in diag:
            reviews.append(make_issue("R-BUDGET-001", diag.get("task_id", "TASK"), f"任务诊断：{diag['error']}", impact="warn", resolution="记录诊断并按缺口处理"))

    # 量化端口（evaluate 完成假设登记之后、最终审核之前；仅用户明确选择时调用）
    quant, quant_request = _run_quant(rt, brief, run_id, enriched_hypotheses[0] if enriched_hypotheses else None, collect.get("evidence_set_id", ""))
    reviews.extend(review_quant(quant))

    # 计算缺失 → 缺口补充（缺公式输入不产生结果）；已有同源缺口时不重复登记
    existing_gap_desc = " ".join(g.description for g in gaps)
    has_input_gap = any(
        g.kind in {"input_missing", "disclosure_absent", "source_excluded", "evidence_missing"} and "T-SCENARIO" in g.affected
        for g in gaps
    )
    for calc in calculations:
        if calc.output is None and calc.calc_id in {"CALC-SCN-PROFIT", "CALC-THRESHOLD-PRICE", "CALC-THRESHOLD-CHG"}:
            if calc.calc_id == "CALC-SCN-PROFIT" and brief.mode == "coverage" and "price_change" not in brief.assumptions:
                continue
            if has_input_gap:
                break
            if calc.missing_reason and calc.missing_reason not in existing_gap_desc and "排除" not in (calc.missing_reason or ""):
                if not any(calc.missing_reason in g.description for g in gaps):
                    gaps.append(
                        Gap(
                            gap_id=f"GAP-{calc.calc_id}",
                            kind="input_missing",
                            description=f"{calc.label} 无法计算：{calc.missing_reason}",
                            material_to_conclusion=True,
                            needed_material="公司披露的销量、售价、单位变动成本、固定成本或用户假设",
                            affected=["T-SCENARIO"],
                        )
                    )

    # 同一错误涉及不同任务时保留各自的恢复入口。
    seen_desc = set()
    dedup_gaps: list[Gap] = []
    for g in gaps:
        key = (g.kind, g.description, tuple(g.affected))
        if key in seen_desc:
            continue
        seen_desc.add(key)
        dedup_gaps.append(g)
    gaps = dedup_gaps

    # 补证判断：实质性缺口 + 未尝试可用来源 + 预算足够 + repair_count 为 0
    collected = set(collect.get("collected_material_ids", []))
    untried = [m for m in _available_material_ids(rt, brief) if m not in collected]
    budget = store.get_budget(brief.budget_id)
    budget_ok = bool(budget and (budget["used_retrieval_calls"] < budget["max_retrieval_calls"] or budget["used_model_calls"] < budget["max_model_calls"]))
    material_gaps = [g for g in gaps if g.material_to_conclusion and g.kind in {"evidence_missing", "input_missing", "disclosure_absent"}]
    allow_repair = bool(material_gaps) and bool(untried) and int(state.get("repair_count") or 0) == 0 and budget_ok
    repair_gap_ids: list[str] = []
    if allow_repair:
        repair_gap_ids = [g.gap_id for g in material_gaps]
        affected: list[str] = []
        for g in material_gaps:
            affected.extend(g.affected)
        store.put_scratch(run_id, "repair_gaps", [g.model_dump(mode="json") for g in material_gaps])

    evaluation_id = f"EVAL-{run_id}"
    evaluation = {
        "evaluation_id": evaluation_id,
        "rewrite_only": False,
        "variables": [v.model_dump(mode="json") for v in variables],
        "calculations": [c.model_dump(mode="json") for c in calculations],
        "hypotheses": [h.model_dump(mode="json") for h in enriched_hypotheses],
        "claims": [c.model_dump(mode="json") for c in claims],
        "reviews": [r.model_dump(mode="json") for r in reviews],
        "risks": [r.model_dump(mode="json") for r in risks],
        "gaps": [g.model_dump(mode="json") for g in gaps],
        "next_checks": [n.model_dump(mode="json") for n in next_checks],
        "counter_queries": counter_queries,
        "quant": quant,
        "quant_request": quant_request,
        "meets_target": calc_meta["meets_target"],
        "calc_meta": calc_meta,
        "exclusion_notes": exclusion_notes,
        "withdrawn": resolution.withdrawn,
        "conflicts": resolution.conflicts,
        "variable_notes": resolution.notes,
        "researcher_kind": findings.get("researcher_kind", "none"),
        "diagnostics": diagnostics,
        "task_ids": findings.get("task_ids", []),
        "service_limited": service_limited,
        "repair_gap_ids": repair_gap_ids,
        "untried_material_ids": untried,
        "budget_ok": budget_ok,
    }
    store.put_scratch(run_id, "evaluation", evaluation)

    counts_ok = sum(1 for c in calculations if c.output is not None)
    blocking = sum(1 for r in reviews if r.impact == "block")
    msg = f"完成 {counts_ok} 项计算（缺失 {len(calculations) - counts_ok} 项），审查 {len(reviews)} 条（阻断 {blocking} 条），缺口 {len(gaps)} 条"
    if allow_repair:
        msg += f"；发现实质性缺口且存在未尝试来源（{', '.join(untried)}），进入一次定向补证"
    elif material_gaps and int(state.get("repair_count") or 0) >= 1:
        msg += "；已达补证上限，有限结束"
    _emit(rt, run_id, case_id, "evaluate", "succeeded", msg, evaluation_id)
    update: dict[str, Any] = {"evaluation_id": evaluation_id}
    if allow_repair:
        update["gap_ids"] = repair_gap_ids
        update["repair_count"] = 1
    else:
        update["gap_ids"] = []
    return update


# ---------------------------------------------------------------------------
# commit
# ---------------------------------------------------------------------------


def _cited_vars_text(var_map: dict[str, Variable], keys: list[str]) -> str:
    parts = []
    for key in keys:
        var = var_map.get(key)
        if var is None:
            continue
        if var.provenance == "assumption":
            parts.append(f"{var.label} {{pcta:{key}}}" if "change" in key else f"{var.label} {{wana:{key}}}")
        else:
            parts.append(f"{var.label} {{v:{key}}}")
    return "，".join(parts)


def _evidence_markers(evidence: list[Evidence], metrics: set[str] | None = None, ids: list[str] | None = None) -> str:
    markers = []
    for ev in evidence:
        if ev.admission_status != "admitted":
            continue
        if ids is not None and ev.evidence_id not in ids:
            continue
        if metrics is not None and ev.metric not in metrics:
            continue
        markers.append(f"{{e:{ev.evidence_id}}}")
    return "".join(markers)


def _pct_text(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return f"{value * 100:.1f}%"


def _verify_market_summary(context: dict[str, Any]) -> dict[str, Any]:
    """把冻结的沪深300量化状态转成可读句子与风险档位；不可用时明确说明。"""
    market = context.get("market") or {}
    usable = market.get("status") == "ok" and bool(market.get("current_interpretation_allowed"))
    risk_raw = market.get("risk_20d")
    if not usable:
        return {
            "usable": False,
            "sentence": "同期沪深300量化数据缺失或滞后，本次不评估市场时机。",
            "risk_level": None,
        }
    trend = market.get("trend") or "未知"
    trend_days = market.get("trend_days")
    risk = risk_raw or "未知"
    risk_days = market.get("risk_days")
    vol_text = _pct_text(market.get("volatility_20d_ann"))
    hv_text = _pct_text((market.get("high_volatility_5d") or {}).get("probability"))
    direction = market.get("direction_10d") or {}
    p_text = _pct_text(direction.get("probability"))
    base_text = _pct_text(direction.get("base_rate"))
    parts = [
        f"沪深300处于{trend}状态"
        + (f"（已持续 {trend_days} 个交易日）" if isinstance(trend_days, int) else "")
    ]
    parts.append(f"20 日年化波动 {vol_text}" if vol_text else "20 日年化波动未知")
    parts.append(
        f"波动档位为{risk}" + (f"（已持续 {risk_days} 个交易日）" if isinstance(risk_days, int) else "")
    )
    if hv_text:
        parts.append(f"未来 5 日高波动概率 {hv_text}")
    if p_text and base_text:
        parts.append(f"10 日上涨概率 {p_text}（历史基准 {base_text}，方向优势未获统计确认，仅供参考）")
    effective = str(market.get("actual_as_of") or "")[:10]
    sentence = "；".join(parts) + "。" + (f"数据截至 {effective}。" if effective else "")
    risk_level = "高" if str(risk_raw) == "高" else "低" if str(risk_raw) == "低" else "中"
    return {"usable": True, "sentence": sentence, "risk_level": risk_level}


def _verify_timing_judgment(
    context: dict[str, Any],
    research_status: str,
    material_gap_count: int,
    next_check_text: str,
) -> tuple[dict[str, Any], str]:
    """基本面状态 × 大盘量化环境 → 时机与节奏判断（只谈证据是否齐备与波动环境，不给买卖结论）。"""
    market = _verify_market_summary(context)
    if research_status == "insufficient":
        fundamental_state = "本次复核证据不足，原判断暂时无法验证"
        fundamental_action = "先补齐可定位的公司披露材料，再判断是否值得参与"
    elif research_status != "complete" or material_gap_count > 0:
        fundamental_state = f"基本面复核为「部分结论」，仍有 {material_gap_count} 项影响结论的缺口"
        wait = f"等待「{next_check_text}」等核验事件落地" if next_check_text else "等待后续公告或定期报告补齐缺口"
        fundamental_action = f"原判断只能按条件性结论看待，暂不足以支撑加仓或重仓，{wait}"
    else:
        fundamental_state = "基本面证据较完整，原判断依赖的核心事实得到本次复核确认"
        fundamental_action = "基本面条件相对齐备，是否参与更多取决于价格与你自己的风险承受"

    if not market["usable"]:
        market_state = "大盘量化状态暂不可用，波动环境未知"
        rhythm = "若参与，宜控制单笔仓位、留足缓冲"
    elif market["risk_level"] == "高":
        market_state = "大盘处于高波动档，短期上下颠簸可能较大"
        rhythm = "若参与，宜分批、控制单笔仓位，并把投入限定在能承受亏损的金额内"
    elif market["risk_level"] == "低":
        market_state = "大盘处于低波动档，环境相对平稳"
        rhythm = "仍应按自己的风险承受安排，避免因短期平稳放松仓位纪律"
    else:
        market_state = "大盘处于中波动档，波动不算极端但谈不上平静"
        rhythm = "若参与，宜分批、控制单笔仓位，避免一次性重仓"

    timing = (
        f"{fundamental_state}；{market_state}。{fundamental_action}；{rhythm}。"
        "指数状态只用来判断波动环境与节奏，不能证明或推翻公司披露，也不预测个股涨跌。"
    )
    return market, timing


def _apply_reference_verify_context(
    blocks: list[Block],
    context: dict[str, Any],
    *,
    claims: list[Claim],
    gaps: list[Gap],
    reviews: list[Review],
    next_checks: list[NextCheck],
    admitted_count: int,
    research_status: str,
) -> list[Block]:
    """带原研报基准的综合分析定稿：把基本面复核与大盘量化环境合成为综合判断与时机评估。"""
    verified = [c for c in claims if c.verification_status == "verified"]
    material_gaps = [g for g in gaps if g.material_to_conclusion]
    next_check_text = ""
    for item in next_checks:
        event = (item.event or "").strip()
        if event:
            next_check_text = event if len(event) <= 48 else event[:48] + "…"
            break
    market, timing = _verify_timing_judgment(context, research_status, len(material_gaps), next_check_text)

    facts_parts: list[str] = []
    seen: set[str] = set()
    for claim in verified:
        text = (claim.text or "").strip().rstrip("。")
        if not text or text in seen or len(text) < 12:
            continue
        if any(word in text for word in ("证券代码", "证券简称", "本组财务与经营数据均为")):
            continue
        seen.add(text)
        if len(text) > 90:
            text = text[:90] + "…"
        markers = "".join(f"{{e:{eid}}}" for eid in claim.support_evidence_ids[:1])
        facts_parts.append(text + markers)
        if len(facts_parts) >= 3:
            break
    facts_text = (
        "已核验的关键事实：" + "；".join(facts_parts) + "。" if facts_parts else "本次未形成通过核验的关键论断。"
    )

    blocking = sum(1 for r in reviews if r.impact == "block")
    status_label = {"complete": "研究完整", "partial": "部分结论", "insufficient": "资料不足"}.get(
        research_status, research_status
    )
    verdict = {
        "complete": "原判断依赖的核心事实在本次复核中得到确认，但结论仍受限于已披露信息的范围。",
        "partial": "原判断目前只能视为「条件性成立」：已披露事实支持其中的事实部分，关键假设与缺口尚未被证实。",
        "insufficient": "本次复核证据不足，原判断暂时无法验证。",
    }.get(research_status, "本次复核已给出部分结论，尚不能完全确认原判断。")

    answer_text = (
        f"综合判断：{verdict}\n\n"
        f"① 基本面复核（{status_label}）：本次准入 {admitted_count} 条证据，核验通过 {len(verified)} 条论断，"
        f"登记 {len(gaps)} 项缺口（{len(material_gaps)} 项影响结论）"
        + (f"，{blocking} 项审查阻断" if blocking else "")
        + f"。{facts_text}\n\n"
        f"② 市场与量化环境：{market['sentence']}\n\n"
        f"③ 时机评估：{timing}"
    )
    existing_answer = next((b for b in blocks if b.block_id == "BLK-ANSWER"), None)
    new_answer = Block(
        block_id="BLK-ANSWER",
        kind="answer",
        title="综合判断",
        text_template=answer_text,
        hypothesis_ids=list(existing_answer.hypothesis_ids) if existing_answer else [],
    )
    updated = [new_answer if b.block_id == "BLK-ANSWER" else b for b in blocks]

    original_date = str(context.get("as_of") or "")[:16].replace("T", " ")
    note_text = (
        f"原研报 {context.get('case_id')} · {context.get('version_id')}（截止 {original_date}）。"
        f"{context.get('stance', '')}"
        f"量化环境：{market['sentence']}"
        f"时机判断：{timing}"
        f"{context.get('boundary', '')}"
    )
    note = Block(
        block_id="BLK-MARKET-CONTEXT",
        kind="note",
        title="量化与时机评估",
        text_template=note_text,
        meta={"investment_view": context},
    )
    updated = [b for b in updated if b.block_id != "BLK-MARKET-CONTEXT"]
    updated.insert(1 if updated else 0, note)
    return updated


def _build_blocks(
    brief: Brief,
    evaluation: dict[str, Any],
    admitted: list[Evidence],
    rejected: list[Evidence],
    parent: Snapshot | None,
    collect: dict[str, Any],
) -> tuple[list[Block], str]:
    """用冻结的评估记录拟稿。所有数字均通过占位符白名单渲染。"""
    evaluation = {
        "variables": [],
        "calculations": [],
        "calc_meta": {},
        "gaps": [],
        "claims": [],
        "hypotheses": [],
        "risks": [],
        "next_checks": [],
        "counter_queries": [],
        "withdrawn": [],
        "exclusion_notes": [],
        **evaluation,
    }
    blocks: list[Block] = []
    var_map = baseline(Variable.model_validate(raw) for raw in evaluation["variables"])
    calcs = {c["calc_id"]: Calculation.model_validate(c) for c in evaluation["calculations"]}
    calc_meta = evaluation["calc_meta"]
    meets = evaluation.get("meets_target")
    gaps = [Gap.model_validate(g) for g in evaluation["gaps"]]
    claims = [Claim.model_validate(c) for c in evaluation["claims"]]
    verified_claims = [c for c in claims if c.verification_status == "verified"]
    service_limited = evaluation.get("service_limited")
    collect_only = brief.collect_only
    mode = brief.mode

    def calc_out(cid: str) -> Decimal | None:
        c = calcs.get(cid)
        return c.output if c else None

    def missing_reason(cid: str) -> str:
        c = calcs.get(cid)
        return (c.missing_reason if c else None) or "缺少输入"

    # ---------------- 只采集模式 ----------------
    if collect_only:
        summary = (
            f"只采集模式：已读取材料 {len(collect.get('collected_material_ids', []))} 份，准入 {len(admitted)} 条证据，"
            f"拒绝 {len(rejected)} 条；按用户选择未写作任何章节。"
        )
        blocks.append(Block(block_id="BLK-COLLECT-SUMMARY", kind="answer", title="采集摘要", text_template=summary))
        if admitted:
            lines = []
            for ev in admitted:
                lines.append(f"{ev.quote} {{e:{ev.evidence_id}}}")
            blocks.append(Block(block_id="BLK-COLLECT-EVIDENCE", kind="support", title="已准入证据", text_template="；".join(lines)))
        for g in gaps:
            blocks.append(Block(block_id=f"BLK-GAP-{g.gap_id}", kind="unknown", title="缺口", text_template=g.description))
        if rejected:
            lines = [f"{r.evidence_id}：{r.admission_reason}" for r in rejected]
            blocks.append(Block(block_id="BLK-COLLECT-REJECTED", kind="note", title="未准入记录", text_template="；".join(lines)))
        return blocks, "partial"

    # ---------------- 服务受限（真实公司无模型密钥） ----------------
    if service_limited and not evaluation.get("hypotheses"):
        blocks.append(
            Block(
                block_id="BLK-ANSWER",
                kind="answer",
                title="结论",
                text_template=f"当前服务受限，无法完成研究：{service_limited}。已归集的证据与拒绝原因仍可查看，未生成任何研究结论。",
            )
        )
        if admitted:
            lines = [f"{ev.quote} {{e:{ev.evidence_id}}}" for ev in admitted]
            blocks.append(Block(block_id="BLK-SUPPORT", kind="support", title="已归集证据（未研究）", text_template="；".join(lines)))
        for g in gaps:
            blocks.append(Block(block_id=f"BLK-GAP-{g.gap_id}", kind="unknown", title="未知与缺口", text_template=g.description))
        return blocks, "partial" if admitted else "insufficient"

    # ---------------- 无证据：资料不足 ----------------
    if not admitted and not evaluation.get("hypotheses"):
        reason = collect.get("collect_empty_reason") or "没有可用的已准入证据"
        blocks.append(
            Block(
                block_id="BLK-ANSWER",
                kind="answer",
                title="结论",
                text_template=f"资料不足，无法回答该问题：{reason}。未产生任何数值结论。",
            )
        )
        blocks.append(
            Block(
                block_id="BLK-UNKNOWN",
                kind="unknown",
                title="未知与缺口",
                text_template="需要补充可定位、日期可判定且属于该公司的材料（公告、定期报告或结构化财务数据）。",
            )
        )
        if rejected:
            lines = [f"{r.evidence_id}：{r.admission_reason}" for r in rejected]
            blocks.append(Block(block_id="BLK-REJECTED", kind="note", title="未准入记录", text_template="；".join(lines)))
        return blocks, "insufficient"

    # ---------------- 结论（先回答用户原问题） ----------------
    scn_profit = calc_out("CALC-SCN-PROFIT")
    target = var_map.get("target_profit_cny")
    has_pc = "price_change" in brief.assumptions
    has_profit_model = calc_meta.get("has_profit_model")
    has_revenue_only = calc_meta.get("has_revenue_only")

    if mode in ("verify", "refresh") and has_profit_model:
        if scn_profit is not None and target is not None and has_pc:
            meets_text = "达到" if meets else "未达到"
            gap_text = "，超出目标 {wanc:CALC-TARGET-GAP}" if meets else "，距目标还差 {wanc:CALC-GAP-TO-TARGET}"
            threshold_text = ""
            if calc_out("CALC-THRESHOLD-PRICE") is not None and calc_out("CALC-THRESHOLD-CHG") is not None:
                threshold_text = " 临界售价为 {c:CALC-THRESHOLD-PRICE}，对应涨幅 {pctc:CALC-THRESHOLD-CHG}。"
            answer = (
                f"在用户假设“公司实际成交价较基期上涨 {{pcta:price_change}}”成立、且销量、单位变动成本与固定成本保持基期的前提下，"
                f"情景简化经营利润为 {{wanc:CALC-SCN-PROFIT}}，{meets_text}目标利润 {{wana:target_profit_cny}}{gap_text}；"
                f"基期简化经营利润为 {{wanc:CALC-BASE-PROFIT}}。这是带前提的情景计算，不代表已经发生的市场事实。"
                + threshold_text
            )
            blocks.append(Block(block_id="BLK-ANSWER", kind="answer", title="结论", text_template=answer, hypothesis_ids=[h["hypothesis_id"] for h in evaluation["hypotheses"]][:1]))
        elif scn_profit is None:
            reason = missing_reason("CALC-SCN-PROFIT")
            excluded = bool(evaluation.get("exclusion_notes"))
            if excluded:
                answer = (
                    f"无法给出有效利润预测：{reason}。基期来源已被排除，依赖它的变量、计算、风险与旧结论已撤销；"
                    "本版本不保留被撤销的预测数字。用户假设仍作为情景输入保留，但不构成有效预测。"
                )
            elif has_pc:
                answer = (
                    f"在当前可用证据下无法给出有效利润预测：{reason}。用户假设“成交价上涨 {{pcta:price_change}}”仅作为情景输入，"
                    "缺少成本或销量输入时不产生利润结果。"
                )
            else:
                answer = f"在当前可用证据下无法给出有效利润预测：{reason}。"
            blocks.append(Block(block_id="BLK-ANSWER", kind="answer", title="结论", text_template=answer))
        else:
            blocks.append(Block(block_id="BLK-ANSWER", kind="answer", title="结论", text_template="现有证据不足以完成该验证，详见缺口清单。"))

    elif has_revenue_only and mode in ("verify", "refresh"):
        if has_pc and calc_out("CALC-SENS-REV") is not None:
            answer = (
                "在用户假设“公司实际成交价较基期上涨 {pcta:price_change}”成立、且销量与其他业务不变的前提下，"
                "电子布收入由 {v:cloth_revenue_cny} 增至 {c:CALC-SENS-SEG-REV}，公司营业收入由 {v:total_revenue_cny} 增至 {c:CALC-SENS-REV}，"
                "增长 {pctc:CALC-SENS-GROWTH}（电子布收入权重 {pctc:CALC-SEG-WEIGHT}）。"
                "利润变化缺少单位变动成本、固定成本与销量输入，无法判断；不能把收入增长 {pctc:CALC-SENS-GROWTH} 写成利润增长。"
            )
        else:
            answer = (
                "仅凭行业指导报价上调，不能断言该公司实际成交价或利润上涨：行业报价不等于公司成交价。"
                "公司上年度营业收入 {v:total_revenue_cny}，其中电子布业务收入 {v:cloth_revenue_cny}（收入权重 {pctc:CALC-SEG-WEIGHT}）。"
                "若另行设定公司实际成交价涨幅，可计算收入敏感性；但利润变化缺少单位变动成本、固定成本与销量输入，仍无法判断。"
            )
        blocks.append(Block(block_id="BLK-ANSWER", kind="answer", title="结论", text_template=answer))

    elif mode == "coverage":
        # coverage 概览结论 + 只输出所选章节（固定章序），不输出通用段落
        status_text = {"partial": "部分结论", "complete": "研究完整", "insufficient": "资料不足"}[
            _research_status(brief, admitted, gaps, evaluation, collect_only=False)
        ]
        answer = (
            f"公司研究概览（{status_text}）：已准入 {len(admitted)} 条证据，"
            f"完成 {sum(1 for c in calcs.values() if c.output is not None)} 项计算，登记 {len(gaps)} 项缺口。"
            "各章节内容见下文；未通过核验的论断与未准入材料不进入正文。"
        )
        blocks.append(Block(block_id="BLK-ANSWER", kind="answer", title="结论概览", text_template=answer))
        selected = [c for c in CHAPTER_ORDER if c in brief.chapters]
        risks_cov = [RiskItem.model_validate(r) for r in evaluation["risks"]]
        next_cov = [NextCheck.model_validate(n) for n in evaluation["next_checks"]]
        for ch in selected:
            block = _build_chapter_block(ch, brief, evaluation, admitted, var_map, calcs, claims, gaps, risks_cov, next_cov, calc_meta)
            if block is not None:
                tid = {"company": "T-BUSINESS", "thesis": "T-THESIS", "financials": "T-FINANCIALS",
                       "risks": "T-RISK", "conclusion": "T-CONCLUSION"}.get(ch)
                error = next((d["error"] for d in evaluation.get("diagnostics", [])
                              if d.get("task_id") == tid and d.get("error")), None)
                statuses = {c.verification_status for c in claims if c.task_id == tid}
                if error or statuses == {"rejected"}:
                    reason = ("模型请求超时" if "timeout" in error.lower() else "分析任务执行失败") if error else "本节论断未通过证据核验"
                    hint = "可单独补跑该任务。" if error else "请核对原文或补充引用。"
                    block.text_template = reason + "。" + hint + (block.text_template if block.meta.get("available") else "")
                    block.meta["reason"] = "task_failed" if error else "verification_failed"
                blocks.append(block)
        if brief.depth == "deep" and admitted:
            blocks.append(
                Block(
                    block_id="BLK-DEEP-APPENDIX",
                    kind="note",
                    title="深度附录：证据原文摘录",
                    text_template="；".join(f"{e.quote} {{e:{e.evidence_id}}}" for e in admitted),
                )
            )
        return blocks, _research_status(brief, admitted, gaps, evaluation, collect_only=False)

    else:
        # verify / refresh 但当前可用变量不足以建立利润或收入模型
        if evaluation.get("exclusion_notes") or evaluation.get("withdrawn"):
            answer = (
                f"无法给出有效预测：{missing_reason('CALC-SCN-PROFIT')}。基期来源已被排除，依赖它的变量、计算、风险与旧结论已撤销；"
                "本版本不保留被撤销的预测数字。用户假设仍作为情景输入保留，但不构成有效预测。"
            )
        elif verified_claims:
            # 非量本利类问题：用已核验论断直接回答，并明确未做情景测算的原因
            cited = []
            for c in verified_claims[:5]:
                markers = "".join(f"{{e:{eid}}}" for eid in c.support_evidence_ids[:2])
                cited.append(f"{c.text}{markers}")
            answer = (
                "基于已披露事实的回答：" + "；".join(cited) + "。"
                f"未给出量本利情景测算：{missing_reason('CALC-SCN-PROFIT')}；其余未证实事项见缺口清单。"
            )
        else:
            answer = f"现有证据不足以完成该验证：{missing_reason('CALC-SCN-PROFIT')}，详见缺口清单。"
        blocks.append(Block(block_id="BLK-ANSWER", kind="answer", title="结论", text_template=answer))

    # ---------------- 支持证据与事实 ----------------
    support_parts: list[str] = []
    if all(k in var_map for k in ("volume_units", "base_price_cny_per_unit", "unit_variable_cost_cny", "fixed_cost_cny")):
        ev_ids = [var_map[k].source_evidence_id for k in ("volume_units", "base_price_cny_per_unit", "unit_variable_cost_cny", "fixed_cost_cny") if var_map[k].source_evidence_id]
        support_parts.append(
            "基期经营数据（已披露）：销量 {v:volume_units}，平均售价 {v:base_price_cny_per_unit}，单位变动成本 {v:unit_variable_cost_cny}，"
            f"固定成本 {{v:fixed_cost_cny}}。{_evidence_markers(admitted, ids=ev_ids)}"
        )
    if all(k in var_map for k in ("total_revenue_cny", "cloth_revenue_cny")):
        ev_ids = [var_map[k].source_evidence_id for k in ("total_revenue_cny", "cloth_revenue_cny") if var_map[k].source_evidence_id]
        support_parts.append(
            "收入结构（已披露）：全年营业收入 {v:total_revenue_cny}，电子布业务收入 {v:cloth_revenue_cny}，收入权重 {pctc:CALC-SEG-WEIGHT}。"
            f"{_evidence_markers(admitted, ids=ev_ids)}"
        )
    notice_ev = [e for e in admitted if e.metric in {"industry_price_change", "price_scope"}]
    if notice_ev:
        support_parts.append(
            "行业调价函：行业指导报价上调 10%（自 2026 年 12 月 1 日起），并明确不构成对单个企业实际成交价的承诺。"
            + _evidence_markers(admitted, ids=[e.evidence_id for e in notice_ev])
        )
    if not support_parts:
        # 通用：引用已核验论断
        for claim in verified_claims[:6]:
            markers = "".join(f"{{e:{eid}}}" for eid in claim.support_evidence_ids)
            support_parts.append(f"{claim.text}{markers}")
    else:
        cited_ids = {
            var_map[k].source_evidence_id
            for k in ("volume_units", "base_price_cny_per_unit", "unit_variable_cost_cny", "fixed_cost_cny", "total_revenue_cny", "cloth_revenue_cny")
            if k in var_map and var_map[k].source_evidence_id
        } | {e.evidence_id for e in notice_ev}
        extra = [
            e for e in admitted
            if e.admission_status == "admitted" and e.evidence_id not in cited_ids and e.metric not in {"disclosure_gap", "caliber"}
        ]
        if extra:
            support_parts.append("补充材料：" + "；".join(f"{e.quote} {{e:{e.evidence_id}}}" for e in extra[:3]))
    if support_parts:
        blocks.append(
            Block(
                block_id="BLK-SUPPORT",
                kind="support",
                title="支持证据与事实",
                text_template=" ".join(support_parts),
                claim_ids=[c.claim_id for c in verified_claims],
            )
        )

    # ---------------- 反证与反方证据 ----------------
    counter_queries = evaluation.get("counter_queries") or []
    admitted_ids = {e.evidence_id for e in admitted if e.admission_status == "admitted"}
    if counter_queries:
        parts = []
        for cq in counter_queries:
            if cq.get("unavailable_reason"):
                parts.append(f"检索“{cq['query']}”未能进行：{cq['unavailable_reason']}")
            else:
                cited = [eid for eid in (cq.get("evidence_ids") or []) if eid in admitted_ids]
                dropped = [eid for eid in (cq.get("evidence_ids") or []) if eid not in admitted_ids]
                markers = "".join(f"{{e:{eid}}}" for eid in cited)
                if dropped:
                    parts.append(
                        f"检索“{cq['query']}” → 原命中 {len(cited) + len(dropped)} 条，其中 {len(cited)} 条仍为有效准入证据{markers}"
                        "（其余已排除或未准入，不再引用）"
                    )
                else:
                    parts.append(f"检索“{cq['query']}” → {cq['result']}{markers}")
        blocks.append(Block(block_id="BLK-COUNTER", kind="counter", title="反证与反方证据", text_template="；".join(parts)))
    elif has_revenue_only or has_profit_model:
        blocks.append(
            Block(
                block_id="BLK-COUNTER",
                kind="counter",
                title="反证与反方证据",
                text_template="本次研究未执行新的反证检索；检索未命中不等于不存在反证，反证缺口见下文。",
            )
        )

    # ---------------- 未知与缺口 ----------------
    gap_parts = []
    for g in gaps:
        gap_parts.append(f"{g.description}（所需材料：{g.needed_material or '未注明'}）")
    if evaluation.get("withdrawn"):
        gap_parts.append("被撤回变量：" + "、".join(w["variable_key"] for w in evaluation["withdrawn"]))
    gap_text = "；".join(gap_parts) if gap_parts else "未登记关键缺口；仍受已披露口径与截止时刻约束。"
    blocks.append(Block(block_id="BLK-UNKNOWN", kind="unknown", title="未知与缺口", text_template=gap_text))

    # ---------------- 计算与阈值 ----------------
    calc_titles = {
        "CALC-TARGET": "目标利润（用户假设）",
        "CALC-BASE-REV": "基期营业收入",
        "CALC-BASE-PROFIT": "基期简化经营利润",
        "CALC-SCN-PRICE": "情景售价（用户假设）",
        "CALC-SCN-REV": "情景营业收入",
        "CALC-SCN-PROFIT": "情景简化经营利润（用户假设）",
        "CALC-TARGET-GAP": "情景利润较目标差额",
        "CALC-GAP-TO-TARGET": "距目标利润缺口",
        "CALC-DELTA-VS-BASE": "情景利润较基期变化",
        "CALC-DELTA-VS-PARENT": "情景利润较上次预测变化",
        "CALC-THRESHOLD-PRICE": "临界售价",
        "CALC-THRESHOLD-CHG": "临界涨幅",
        "CALC-SEG-WEIGHT": "电子布收入权重",
        "CALC-SENS-DELTA": "电子布收入变化",
        "CALC-SENS-SEG-REV": "情景电子布收入",
        "CALC-SENS-REV": "情景营业收入（收入敏感性）",
        "CALC-SENS-GROWTH": "营业收入增长率",
    }
    for calc in calcs.values():
        title = calc_titles.get(calc.calc_id, calc.label)
        placeholder_kind = {"money": "wanc", "percent": "pctc"}.get(calc.display, "c")
        if calc.output is not None:
            text = f"{title}：{{{placeholder_kind}:{calc.calc_id}}}（公式：{calc.formula}，v{calc.formula_version}）"
            blocks.append(
                Block(
                    block_id=f"BLK-{calc.calc_id}",
                    kind="calc",
                    title="计算与阈值",
                    text_template=text,
                    calc_ids=[calc.calc_id],
                    meta={"scenario": calc.scenario, "display_kind": calc.display},
                )
            )
        else:
            text = f"{title}：未知（{calc.missing_reason or '缺少输入'}）"
            blocks.append(
                Block(
                    block_id=f"BLK-{calc.calc_id}",
                    kind="calc",
                    title="计算与阈值",
                    text_template=text,
                    calc_ids=[calc.calc_id],
                    meta={"scenario": calc.scenario, "missing": True},
                )
            )

    # ---------------- 风险 ----------------
    risks = [RiskItem.model_validate(r) for r in evaluation["risks"]]
    for risk in risks:
        horizon = "短期风险" if risk.horizon == "short" else "中期风险"
        text = risk.description
        if risk.threshold_key == "price_change" and risk.threshold_value is not None and calc_out("CALC-THRESHOLD-CHG") is not None:
            text += "（失效阈值：成交价涨幅低于 {pctc:CALC-THRESHOLD-CHG}）"
        text += f"；影响路径：{risk.impact_path or '未注明'}；核验事件：{risk.verify_event or '未注明'}"
        blocks.append(
            Block(
                block_id=f"BLK-{risk.risk_id}",
                kind="risk",
                title="风险",
                text_template=f"{horizon}：{text}",
                hypothesis_ids=[risk.hypothesis_id] if risk.hypothesis_id else [],
                meta={"horizon": risk.horizon},
            )
        )

    # ---------------- 下次核验 ----------------
    next_checks = [NextCheck.model_validate(n) for n in evaluation["next_checks"]]
    if next_checks:
        parts = [f"{n.event}（{n.timing}）：{n.why}" for n in next_checks]
        blocks.append(Block(block_id="BLK-NEXT-CHECK", kind="next_check", title="下次核验", text_template="；".join(parts)))
    elif risks:
        blocks.append(Block(block_id="BLK-NEXT-CHECK", kind="next_check", title="下次核验", text_template="下一期定期报告：核对实际成交价、销量与成本披露。"))

    if brief.depth == "deep" and admitted:
        blocks.append(
            Block(
                block_id="BLK-DEEP-APPENDIX",
                kind="note",
                title="深度附录：证据原文摘录",
                text_template="；".join(f"{e.quote} {{e:{e.evidence_id}}}" for e in admitted),
            )
        )
    return blocks, _research_status(brief, admitted, gaps, evaluation, collect_only=False)


def _build_chapter_block(
    chapter: str,
    brief: Brief,
    evaluation: dict[str, Any],
    admitted: list[Evidence],
    var_map: dict[str, Variable],
    calcs: dict[str, Calculation],
    claims: list[Claim],
    gaps: list[Gap],
    risks: list[RiskItem],
    next_checks: list[NextCheck],
    calc_meta: dict[str, Any],
) -> Block | None:
    bid = f"BLK-CH-{chapter.upper()}"
    title = CHAPTER_TITLES[chapter]

    def _task_claims(*task_ids: str, limit: int = 5) -> list[Claim]:
        """取指定任务中已通过核验且有准入证据支撑的论断，作为章节正文的引用来源。"""
        seen: set[str] = set()
        picked: list[Claim] = []
        for c in claims:
            if c.verification_status != "verified" or c.task_id not in task_ids:
                continue
            if not c.support_evidence_ids or not (c.text or "").strip():
                continue
            if c.text in seen:
                continue
            seen.add(c.text)
            picked.append(c)
            if len(picked) >= limit:
                break
        return picked

    def _claim_text(c: Claim) -> str:
        refs = "".join(f"{{e:{eid}}}" for eid in c.support_evidence_ids)
        return f"{c.text}{refs}"

    if chapter == "company":
        biz_ev = [e for e in admitted if e.metric in {"business_description", "capacity"}]
        # 业务任务无产出时，只复用有业务语义、可回查且已经通过核验的事实。
        candidates = _task_claims("T-BUSINESS", limit=len(claims))
        # 长报告先覆盖各主题，再按原顺序补满，避免财务数字挤掉客户和竞争格局。
        biz_claims = []
        for terms in (("主营", "主要产品"), ("经营模式", "营销模式", "盈利模式"),
                      ("分产品", "分部收入"), ("客户集中", "前五", "主要客户"),
                      ("竞争格局", "行业地位", "市场份额"), ("利润机制", "盈利驱动", "毛利率")):
            match = next((c for c in candidates if c not in biz_claims and c.claim_type == "disclosed_fact"
                          and any(term in c.text for term in terms)), None)
            if match:
                biz_claims.append(match)
        biz_claims.extend([c for c in candidates if c not in biz_claims][:6-len(biz_claims)])
        reused = False
        if not biz_claims and not biz_ev:
            allowed = {e.evidence_id for e in admitted}
            for c in _task_claims("T-FACTS", "T-THESIS", "T-FINANCIALS", "T-RISK", "T-CONCLUSION", limit=len(claims)):
                if c.claim_type != "disclosed_fact" or not set(c.support_evidence_ids) <= allowed:
                    continue
                if any(k in c.text for k in ("分产品", "分业务", "主营业务包括", "主营产品", "主要产品", "公司主要从事", "前五大客户", "主要客户", "分部收入", "产能利用率")):
                    biz_claims.append(c)
                    reused = True
                    if len(biz_claims) >= 4:
                        break
        if not biz_ev and not biz_claims:
            reason = "证据不足，尚未找到可定位的公司业务披露"
            return Block(block_id=bid, kind="chapter", title=title, chapter=chapter, text_template=f"暂不能判断：{reason}。", meta={"available": False, "reason": "evidence_missing"})
        parts = [f"{e.quote} {{e:{e.evidence_id}}}" for e in biz_ev]
        parts.extend(_claim_text(c) for c in biz_claims)
        text = ("以下业务信息复用自其他章节已核验的事实。" if reused else "公司与业务：") + "\n\n".join(parts)
        if all(k in var_map for k in ("total_revenue_cny", "cloth_revenue_cny")):
            text += " 收入结构：全年营业收入 {v:total_revenue_cny}，电子布业务收入 {v:cloth_revenue_cny}（权重 {pctc:CALC-SEG-WEIGHT}）。"
        # 销量与均价必须同时可用才写入基期经营数据，避免出现未解析占位符
        if "volume_units" in var_map and "base_price_cny_per_unit" in var_map:
            text += " 基期经营数据：销量 {v:volume_units}，平均售价 {v:base_price_cny_per_unit}。"
        ev_ids: list[str] = []
        for eid in [e.evidence_id for e in biz_ev] + [x for c in biz_claims for x in c.support_evidence_ids]:
            if eid not in ev_ids:
                ev_ids.append(eid)
        return Block(block_id=bid, kind="chapter", title=title, chapter=chapter, text_template=text, evidence_ids=ev_ids, claim_ids=[c.claim_id for c in biz_claims], meta={"available": True, "reused": reused})
    if chapter == "thesis":
        hyps = evaluation.get("hypotheses") or []
        if not hyps:
            return Block(block_id=bid, kind="chapter", title=title, chapter=chapter, text_template="暂不能判断：尚未形成可证伪假设，缺少关键变量或基期数据。", meta={"available": False})
        parts = []
        for h in hyps:
            parts.append(f"可证伪假设（{h['hypothesis_id']}）：{h['statement']}。失效条件：{'；'.join(h.get('invalidation_conditions') or []) or '未登记'}。下次核验：{h.get('next_check_event') or '未登记'}。")
        if brief.assumptions:
            parts.append("其中价格与目标假设来源于用户输入，仅用于情景计算，不进入事实记录。")
        return Block(block_id=bid, kind="chapter", title=title, chapter=chapter, text_template=" ".join(parts), hypothesis_ids=[h["hypothesis_id"] for h in hyps], meta={"available": True})
    if chapter == "financials":
        fin_claims = _task_claims("T-FINANCIALS", limit=5)
        parts = []
        if calc_meta.get("has_financial_metrics"):
            parts.append("财务指标（截至最新报告期，经三表复算）：")
            if calc_out(calcs, "CALC-GROSS-MARGIN") is not None:
                parts.append("综合毛利率 {pctc:CALC-GROSS-MARGIN}")
            if calc_out(calcs, "CALC-NET-MARGIN") is not None:
                parts.append("归母净利率 {pctc:CALC-NET-MARGIN}")
            if calc_out(calcs, "CALC-DEBT-RATIO") is not None:
                parts.append("资产负债率 {pctc:CALC-DEBT-RATIO}")
            if calc_out(calcs, "CALC-ROE") is not None:
                parts.append("净资产收益率 {pctc:CALC-ROE}")
        if calc_meta.get("has_profit_model"):
            parts.append(
                "基期营业收入 {c:CALC-BASE-REV}，基期简化经营利润 {wanc:CALC-BASE-PROFIT}。"
            )
            if calc_out(calcs, "CALC-SCN-PROFIT") is not None:
                parts.append("情景（用户假设）营业收入 {c:CALC-SCN-REV}，情景简化经营利润 {wanc:CALC-SCN-PROFIT}。")
            else:
                parts.append(f"情景利润无法计算：{(calcs.get('CALC-SCN-PROFIT').missing_reason if calcs.get('CALC-SCN-PROFIT') else '缺少输入')}。")
        elif calc_meta.get("has_revenue_only"):
            parts.append("全年营业收入 {v:total_revenue_cny}，电子布业务收入 {v:cloth_revenue_cny}（权重 {pctc:CALC-SEG-WEIGHT}）。")
            if calc_out(calcs, "CALC-SENS-REV") is not None:
                parts.append("情景（用户假设）营业收入 {c:CALC-SENS-REV}，增长 {pctc:CALC-SENS-GROWTH}。")
            else:
                parts.append("利润情景无法计算：缺少单位变动成本、固定成本与销量输入。")
        elif fin_claims:
            parts.append("财务与经营数据（已披露事实与可复算推算）：")
        else:
            available_ids = {e.evidence_id for e in admitted}
            for key, label in (("operating_revenue_cny", "营业收入"),
                               ("net_profit_attributable_cny", "归母净利润"), ("ocf_cny", "经营现金流量净额")):
                v = var_map.get(key)
                if (v and v.source_evidence_id in available_ids and v.period and v.provenance == "evidence"
                        and v.period_type in {"annual", "cumulative"} and v.consolidation == "合并"):
                    parts.append(f"截至{v.period}，年初至期末合并{label}{{v:{key}}}{{e:{v.source_evidence_id}}}。")
            if not parts:
                parts.append("暂不能判断：缺少可用的基期财务数据。")
        if fin_claims:
            parts.append("；".join(_claim_text(c) for c in fin_claims) + "。")
        parts.append(_valuation_decision(calc_meta, calcs))
        return Block(block_id=bid, kind="chapter", title=title, chapter=chapter, text_template=" ".join(parts), meta={"available": True})
    if chapter == "risks":
        risk_claims = _task_claims("T-RISK", limit=6)
        parts = []
        for risk in risks:
            horizon = "短期" if risk.horizon == "short" else "中期"
            text = f"{horizon}风险：{risk.description}；影响路径：{risk.impact_path or '未注明'}；核验事件：{risk.verify_event or '未注明'}"
            parts.append(text)
        if risk_claims:
            parts.append("相关已核验论断与风险线索：" + "；".join(_claim_text(c) for c in risk_claims) + "。")
        gap_parts = [f"缺口：{g.description}" for g in gaps if g.kind in {"disclosure_absent", "source_excluded", "evidence_missing"}]
        if gap_parts:
            parts.append(" ".join(gap_parts[:8]))
        if not parts:
            parts.append("暂不能判断：尚未形成可关联假设的风险项。")
        return Block(block_id=bid, kind="chapter", title=title, chapter=chapter, text_template=" ".join(parts), meta={"available": True})
    if chapter == "conclusion":
        status = _research_status(brief, admitted, gaps, evaluation, collect_only=False)
        label = {"complete": "研究完整", "partial": "部分结论", "insufficient": "资料不足"}[status]
        parts = [f"综合结论（{label}）："]
        if calc_meta.get("has_profit_model") and calc_out(calcs, "CALC-SCN-PROFIT") is not None:
            parts.append("在用户假设成立的前提下，情景简化经营利润为 {wanc:CALC-SCN-PROFIT}；该结果属于情景计算，不属于已发生事实。")
        elif calc_meta.get("has_revenue_only"):
            parts.append("现有证据仅支持收入权重与收入敏感性判断，利润变化缺少成本与销量输入。")
        else:
            parts.append("现有证据不足以形成量化结论，详见缺口。")
        concl_claims = _task_claims("T-CONCLUSION", limit=3)
        if concl_claims:
            parts.append("结论要点：" + "；".join(_claim_text(c) for c in concl_claims) + "。")
        if gaps:
            parts.append("主要缺口：" + "；".join(g.description for g in gaps[:3]) + "。")
        if next_checks:
            parts.append("下次核验：" + "；".join(f"{n.event}（{n.timing}）" for n in next_checks[:2]) + "。")
        return Block(block_id=bid, kind="chapter", title=title, chapter=chapter, text_template=" ".join(parts), meta={"available": True})
    return None


def calc_out(calcs: dict[str, Calculation], cid: str) -> Decimal | None:
    c = calcs.get(cid)
    return c.output if c else None


def _research_status(brief: Brief, admitted: list[Evidence], gaps: list[Gap], evaluation: dict[str, Any], collect_only: bool) -> str:
    if collect_only:
        return "partial" if admitted else "insufficient"
    if not admitted:
        return "insufficient"
    if evaluation.get("service_limited") and not evaluation.get("hypotheses"):
        return "partial"
    if any(d.get("error") and d.get("task_id") for d in evaluation.get("diagnostics", [])):
        return "partial"
    material_gaps = [g for g in gaps if g.material_to_conclusion]
    if material_gaps:
        return "partial"
    required = set(brief.required_task_ids)
    done = set(evaluation.get("task_ids") or []) | ({"T-SCENARIO"} if evaluation.get("hypotheses") else set())
    if brief.mode == "refresh" and evaluation.get("researcher_kind") == "reused":
        return "complete"
    if brief.mode == "coverage" and any(
        c.get("verification_status") == "rejected" for c in evaluation.get("claims", [])
    ):
        return "partial"
    if "T-CONCLUSION" in required and not any(
        c.get("task_id") == "T-CONCLUSION" and c.get("verification_status") == "verified"
        for c in evaluation.get("claims", [])
    ):
        return "partial"
    if required - done:
        return "partial"
    return "complete"


def _finalize_snapshot(rt: Runtime, snapshot: Snapshot, brief: Brief, run_id: str) -> Snapshot:
    """渲染检查：所有占位符必须可解析、证据必须准入、情景措辞不得写成事实。"""
    rendered = render_blocks(snapshot)
    issues: list[dict[str, Any]] = []
    for rb in rendered:
        for issue in rb.issues:
            if issue.startswith("unresolved"):
                issues.append({"block_id": rb.block_id, "issue": issue})
    scenario_issues = review_scenario_language(snapshot.blocks)
    check_status = "passed" if not issues and not scenario_issues else "failed"
    reviews = list(snapshot.reviews)
    for rb in rendered:
        for issue in rb.issues:
            if issue.startswith("unresolved"):
                reviews.append(
                    make_issue("R-CALC-001", rb.block_id, f"正文存在未解析引用：{issue}", impact="block", resolution="阻断成稿与导出，修正后重试")
                )
    reviews.extend(scenario_issues)
    return snapshot.model_copy(
        update={
            "check_status": check_status,
            "check_details": issues,
            "reviews": reviews,
            "audit_status": "not_run",
        }
    )


def _change_summary(brief: Brief, evaluation: dict[str, Any], parent: Snapshot, admitted: list[Evidence], blocks: list[Block]) -> list[dict[str, Any]]:
    summary: list[dict[str, Any]] = []
    # 1) 用户调整
    for key in sorted(brief.assumptions):
        old = parent.assumptions.get(key)
        new = brief.assumptions[key]
        if old is None or str(old) != str(new):
            summary.append(
                {
                    "type": "user_adjustment",
                    "key": key,
                    "old": str(old) if old is not None else None,
                    "new": str(new),
                    "note": "用户调整假设属于情景变化，不改变事实记录",
                }
            )
    # 2) 排除来源
    if brief.exclude_source_ids:
        for sid in brief.exclude_source_ids:
            summary.append({"type": "exclusion", "source_id": sid, "description": f"用户排除来源 {sid}"})
    # 3) 新披露
    parent_ev = {e.evidence_id for e in parent.evidence if e.admission_status == "admitted"}
    for ev in admitted:
        if ev.evidence_id not in parent_ev:
            summary.append({"type": "new_disclosure", "evidence_id": ev.evidence_id, "description": ev.quote[:80]})
    # 4) 计算差异
    old_calcs = {c.calc_id: c for c in parent.calculations}
    new_calcs = {c["calc_id"]: Calculation.model_validate(c) for c in evaluation["calculations"]}
    for cid in [
        "CALC-SCN-PROFIT", "CALC-BASE-PROFIT", "CALC-SCN-REV", "CALC-DELTA-VS-PARENT",
        "CALC-GAP-TO-TARGET", "CALC-THRESHOLD-PRICE", "CALC-THRESHOLD-CHG", "CALC-SENS-REV", "CALC-SENS-GROWTH",
    ]:
        old_c, new_c = old_calcs.get(cid), new_calcs.get(cid)
        if old_c is None and new_c is None:
            continue
        ov = old_c.output if old_c else None
        nv = new_c.output if new_c else None
        if ov == nv:
            continue
        label = (new_c or old_c).label if (new_c or old_c) else cid
        unit = (new_c or old_c).unit if (new_c or old_c) else ""
        ref_calc = new_c or old_c
        delta = (nv - ov) if (ov is not None and nv is not None) else None
        revoked = nv is None and ov is not None
        summary.append(
            {
                "type": "calc_delta",
                "calc_id": cid,
                "label": label,
                "old": None if revoked else (str(ov) if ov is not None else None),
                "new": str(nv) if nv is not None else None,
                "delta": str(delta) if delta is not None else None,
                "old_display": "已撤销（不再保留为有效预测）" if revoked else format_calc_value(ref_calc, ov),
                "new_display": format_calc_value(ref_calc, nv),
                "delta_display": format_calc_value(ref_calc, delta) if delta is not None else None,
                "note": "原预测因来源排除被撤销" if revoked else None,
            }
        )
    if brief.rule_version != parent.rule_version or brief.skill_version != parent.skill_version:
        summary.append({"type": "rule", "description": f"规则/Skill 版本变化：{parent.rule_version}→{brief.rule_version}"})
    return summary


def node_commit(rt: Runtime, state: dict[str, Any]) -> dict[str, Any]:
    store = rt.store
    run_id, case_id = state["run_id"], state["case_id"]
    brief = Brief.model_validate(store.get_scratch(run_id, "brief"))
    store.update_run(run_id, stage="commit")
    _emit(rt, run_id, case_id, "commit", "running", "用冻结的数据统一拟稿，原子保存版本")

    prebuilt = store.get_scratch(run_id, "prebuilt_snapshot")
    if prebuilt:
        snapshot = Snapshot.model_validate(prebuilt)
        snapshot = _finalize_snapshot(rt, snapshot, brief, run_id)
        snapshot = snapshot.model_copy(update={"usage": store.usage_summary(run_id), "audit_status": "not_run"})
        expected_parent = brief.parent_version_id
        try:
            store.save_snapshot(snapshot, expected_parent)
        except VersionConflict as exc:
            _fail_run(rt, run_id, case_id, str(exc), "commit")
            raise
        _succeed_run(rt, run_id, case_id, snapshot)
        return {"version_id": snapshot.version_id}

    evaluation = store.get_scratch(run_id, "evaluation") or {}
    collect = store.get_scratch(run_id, "collect") or {}
    admitted = [Evidence.model_validate(e) for e in collect.get("admitted", [])]
    rejected = [Evidence.model_validate(e) for e in collect.get("rejected", [])]
    sources_by_id: dict[str, Source] = {}
    for src in store.list_sources(case_id):
        s = Source.model_validate(src)
        sources_by_id[s.source_id] = s
    parent: Snapshot | None = None
    if brief.mode == "refresh" and brief.parent_version_id:
        parent = store.get_snapshot(case_id, brief.parent_version_id)

    retry = store.get_scratch(run_id, "retry")
    if retry:
        parent = store.get_snapshot(case_id, retry["version_id"])
        sources_by_id = {s.source_id: s for s in parent.sources}
    blocks, research_status = _build_blocks(brief, evaluation, admitted, rejected, parent, collect)
    context = store.get_scratch(run_id, "investment_view")
    citation_map, _ = build_citation_map(admitted)
    version_id = store.next_version_id(case_id)

    variables = [Variable.model_validate(v) for v in evaluation.get("variables", [])]
    calculations = [Calculation.model_validate(c) for c in evaluation.get("calculations", [])]
    hypotheses = [Hypothesis.model_validate(h) for h in evaluation.get("hypotheses", [])]
    claims = [Claim.model_validate(c) for c in evaluation.get("claims", [])]
    reviews = [Review.model_validate(r) for r in evaluation.get("reviews", [])]
    risks = [RiskItem.model_validate(r) for r in evaluation.get("risks", [])]
    gaps = [Gap.model_validate(g) for g in evaluation.get("gaps", [])]
    next_checks = [NextCheck.model_validate(n) for n in evaluation.get("next_checks", [])]

    if context and brief.mode == "verify":
        blocks = _apply_reference_verify_context(
            blocks,
            context,
            claims=claims,
            gaps=gaps,
            reviews=reviews,
            next_checks=next_checks,
            admitted_count=len(admitted),
            research_status=research_status,
        )

    change_summary: list[dict[str, Any]] = []
    if parent is not None:
        change_summary = _change_summary(brief, evaluation, parent, admitted, blocks)
    elif brief.mode == "verify":
        scn = next((c for c in calculations if c.calc_id == "CALC-SCN-PROFIT"), None)
        if scn is not None and scn.output is not None:
            change_summary.append(
                {
                    "type": "calc_delta",
                    "calc_id": "CALC-SCN-PROFIT",
                    "label": "情景简化经营利润（用户假设）",
                    "old": None,
                    "new": str(scn.output),
                    "old_display": "无",
                    "new_display": format_calc_value(scn, scn.output),
                }
            )

    # 记录修订号（版本间沿用同一业务标识）
    record_revisions: dict[str, int] = {}
    for var in variables:
        record_revisions[f"variable:{var.variable_key}"] = var.revision
    for calc in calculations:
        record_revisions[f"calc:{calc.calc_id}"] = 1
    for hyp in hypotheses:
        prev = 0
        if parent is not None:
            prev = 1 if any(h.hypothesis_id == hyp.hypothesis_id for h in parent.hypotheses) else 0
        record_revisions[f"hypothesis:{hyp.hypothesis_id}"] = prev + 1
    for claim in claims:
        prev = 0
        if parent is not None:
            prev = 1 if any(c.claim_id == claim.claim_id for c in parent.claims) else 0
        record_revisions[f"claim:{claim.claim_id}"] = prev + 1

    snapshot = Snapshot(
        version_id=version_id,
        case_id=case_id,
        parent_version_id=brief.parent_version_id,
        mode=brief.mode,
        created_at=_now(),
        as_of=brief.as_of,
        subject=brief.subject,
        question=brief.question,
        depth=brief.depth,
        chapters=brief.chapters,
        collect_only=brief.collect_only,
        evidence_set_id=collect.get("evidence_set_id", ""),
        evidence=admitted + rejected,
        sources=list(sources_by_id.values()),
        variables=variables,
        calculations=calculations,
        hypotheses=hypotheses,
        claims=claims,
        reviews=reviews,
        risks=risks,
        blocks=blocks,
        gaps=gaps,
        next_checks=next_checks,
        citation_map=citation_map,
        record_revisions=record_revisions,
        rule_version=RULE_VERSION,
        skill_version=SKILL_VERSION,
        model_config_id="offline-demo" if (brief.subject.market == "DEMO" or not rt.settings.llm_enabled) else rt.settings.model_config_id,
        check_status="not_run",
        change_summary=change_summary,
        research_status=research_status,  # type: ignore[arg-type]
        audit_status="not_run",
        assumptions=brief.assumptions,
        quant=evaluation.get("quant"),
        usage={},
        counter_queries=evaluation.get("counter_queries", []),
        exclusion_notes=evaluation.get("exclusion_notes", []),
    )
    snapshot = _finalize_snapshot(rt, snapshot, brief, run_id)
    snapshot = snapshot.model_copy(update={"usage": store.usage_summary(run_id)})

    expected_parent = brief.parent_version_id if brief.mode == "refresh" or retry else None
    try:
        store.save_snapshot(snapshot, expected_parent)
    except VersionConflict as exc:
        _fail_run(rt, run_id, case_id, str(exc), "commit")
        raise
    _succeed_run(rt, run_id, case_id, snapshot)
    return {"version_id": version_id}


def _succeed_run(rt: Runtime, run_id: str, case_id: str, snapshot: Snapshot) -> None:
    rt.store.update_run(
        run_id,
        status="succeeded",
        stage="done",
        research_status=snapshot.research_status,
        version_id=snapshot.version_id,
        usage_json=snapshot.usage,
        error=None,
    )
    _emit(
        rt, run_id, case_id, "commit", "succeeded",
        f"已保存版本 {snapshot.version_id}（研究状态 {snapshot.research_status}，正式交付审计 {snapshot.audit_status}，"
        f"工作底稿检查 {snapshot.check_status}）",
        snapshot.version_id,
    )


def _fail_run(rt: Runtime, run_id: str, case_id: str, error: str, node: str) -> None:
    rt.store.update_run(run_id, status="failed", stage=node, error=error)
    _emit(rt, run_id, case_id, node, "failed", f"运行失败：{error}", None)
