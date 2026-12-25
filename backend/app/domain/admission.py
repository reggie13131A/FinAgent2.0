"""证据准入与口径规则：不依赖模型，可独立单测。

准入顺序：公司身份 → 当时可知 → 版本可用 → 可定位正文 → 来源独立性 → 口径匹配。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from .finance import convert_unit
from .quote_check import check_numbers, scope_issues, period_issues
from .metrics import normalize, invalid_basis, period_key
from .schemas import Evidence, Source, Subject, Variable

CLUE_ONLY_DOC_TYPES = {"web_summary", "title", "secondhand", "search_snippet"}


def ensure_aware(dt: datetime | None) -> datetime | None:
    return dt


@dataclass
class AdmissionContext:
    subject: Subject
    as_of: datetime
    known_companies: dict[str, str] = field(default_factory=dict)


@dataclass
class AdmissionOutcome:
    admitted: list[Evidence] = field(default_factory=list)
    rejected: list[Evidence] = field(default_factory=list)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    independent_source_count: int = 0
    version_notes: list[str] = field(default_factory=list)
    origin_map: dict[str, str] = field(default_factory=dict)  # evidence_id -> origin_id


def _reject(ev: Evidence, reason: str) -> Evidence:
    copy = ev.model_copy(deep=True)
    copy.admission_status = "rejected"
    copy.admission_reason = reason
    return copy


def _identity_ok(ev: Evidence, source: Source, ctx: AdmissionContext) -> tuple[bool, str]:
    is_demo_subject = ctx.subject.market == "DEMO"
    is_demo_material = bool(source.simulated or ev.simulated)
    if is_demo_subject and not is_demo_material:
        return False, "真实材料不得混入 DEMO 演示档案"
    if not is_demo_subject and is_demo_material:
        return False, "DEMO 演示材料与真实公司命名空间隔离，不得用于真实公司"
    company = (ev.company or "").strip()
    if company not in {ctx.subject.ticker, ctx.subject.name}:
        return False, f"公司身份不匹配：证据属于 {company or '未知主体'}，与 {ctx.subject.ticker}/{ctx.subject.name} 不符"
    known_name = ctx.known_companies.get(ctx.subject.ticker)
    if known_name and known_name != ctx.subject.name:
        return False, f"公司身份不匹配：{ctx.subject.ticker} 对应 {known_name}，请求名称为 {ctx.subject.name}"
    return True, ""


def _availability(source: Source, ev: Evidence, as_of: datetime) -> tuple[bool, datetime | None, str]:
    """当时可知 + 版本可用。返回 (可用, 可用时间, 版本说明)。"""
    if source.disclosed_at is None:
        return False, None, "缺少披露日期，无法判定当时可知"
    disclosed = ev.available_at or source.disclosed_at
    revised = source.revised_at
    if revised is not None:
        is_revised_evidence = ev.revision >= 2 or source.doc_version not in {"v1", ""}
        if as_of < revised:
            if is_revised_evidence:
                return False, None, f"修订版于 {revised.isoformat()} 公开，截止时刻尚未可知"
            # 请求截止日早于修订日，只能看到原版本
            if as_of < disclosed:
                return False, None, f"截止时刻早于披露时间 {disclosed.isoformat()}，当时不可知"
            return True, disclosed, "使用原版本（修订版尚未公开）"
        if is_revised_evidence:
            return True, revised, f"使用修订版（原披露 {disclosed.isoformat()}，修订公开 {revised.isoformat()}）"
        if as_of < disclosed:
            return False, None, f"截止时刻早于披露时间 {disclosed.isoformat()}，当时不可知"
        return False, None, f"修订版已于 {revised.isoformat()} 公开，原版本不再作为事实（应使用修订版）"
    if as_of < disclosed:
        return False, None, f"截止时刻早于披露时间 {disclosed.isoformat()}，当时不可知"
    return True, disclosed, ""


def garbled_text(text: str) -> bool:
    """与证据列表一致。保留正常换行、制表和分页符。"""
    return bool(re.search(r"[\x00-\x08\x0b\x0e-\x1f\ufffd]", text))


def _locatable(ev: Evidence, source: Source) -> tuple[bool, str]:
    loc = ev.locator
    if not ev.quote or not ev.quote.strip():
        return False, "缺少原文引文，无法定位正文"
    if garbled_text(ev.quote):
        return False, "疑似乱码，已跳过该片段，请核对原始文件"
    if not loc.quote or not loc.quote.strip():
        return False, "缺少定位信息中的原文"
    if loc.locator_type == "pdf_page" and (loc.page is None or loc.page <= 0):
        return False, "PDF 定位缺少有效页码"
    if loc.locator_type == "table_cell" and not loc.table:
        return False, "表格定位缺少表名"
    if loc.locator_type == "api_field" and not loc.field:
        return False, "接口定位缺少字段"
    if source.text_body:
        if loc.span and len(loc.span) == 2:
            start, end = loc.span
            if 0 <= start < end <= len(source.text_body) and source.text_body[start:end] == ev.quote:
                return True, ""
            if loc.locator_type == "pdf_page":
                return False, "PDF 原文偏移与引文不符"
        normalized_body = re.sub(r"\s+", "", source.text_body)
        normalized_quote = re.sub(r"\s+", "", ev.quote)
        if normalized_quote not in normalized_body:
            return False, "引文无法在原文正文中定位"
    return True, ""


def admit_evidence(
    evidence_list: list[Evidence],
    sources_by_id: dict[str, Source],
    ctx: AdmissionContext,
) -> AdmissionOutcome:
    outcome = AdmissionOutcome()
    origin_first_source: dict[str, str] = {}
    for raw in evidence_list:
        ev = raw.model_copy(deep=True)
        source = sources_by_id.get(ev.source_id)
        if source is None:
            outcome.rejected.append(_reject(ev, f"来源 {ev.source_id} 不存在"))
            continue
        ev.origin_id = source.origin_id or source.source_id
        ev.doc_type = source.doc_type
        ev.simulated = bool(source.simulated or ev.simulated)

        ok, reason = _identity_ok(ev, source, ctx)
        if not ok:
            outcome.rejected.append(_reject(ev, reason))
            continue

        ok, available_at, version_note = _availability(source, ev, ctx.as_of)
        if not ok:
            outcome.rejected.append(_reject(ev, version_note))
            continue
        ev.available_at = ev.available_at or available_at
        ev.source_version_note = "；".join(filter(None, [ev.source_version_note, version_note]))

        if source.doc_type in CLUE_ONLY_DOC_TYPES:
            outcome.rejected.append(_reject(ev, "网页摘要/标题/二手摘录仅作线索，未准入为事实"))
            continue

        ok, reason = _locatable(ev, source)
        if not ok:
            outcome.rejected.append(_reject(ev, reason))
            continue

        # 来源独立性：不同来源的转载若同属一个原始出处，只计一源
        first_source = origin_first_source.get(ev.origin_id)
        if first_source is not None and first_source != ev.source_id:
            outcome.rejected.append(
                _reject(ev, f"与来源 {first_source} 同一原始出处（{ev.origin_id}），转载仅计一源")
            )
            continue
        origin_first_source[ev.origin_id] = ev.source_id
        ev.admission_status = "admitted"
        ev.admission_reason = version_note or "通过准入检查"
        outcome.admitted.append(ev)
        outcome.origin_map[ev.evidence_id] = ev.origin_id
        if version_note:
            outcome.version_notes.append(f"{ev.evidence_id}：{version_note}")

    outcome.independent_source_count = len({e.origin_id for e in outcome.admitted})
    for rej in outcome.rejected:
        outcome.diagnostics.append(
            {
                "evidence_id": rej.evidence_id,
                "source_id": rej.source_id,
                "status": "rejected",
                "reason": rej.admission_reason,
            }
        )
    for adm in outcome.admitted:
        outcome.diagnostics.append(
            {
                "evidence_id": adm.evidence_id,
                "source_id": adm.source_id,
                "status": "admitted",
                "reason": adm.admission_reason,
            }
        )
    return outcome


# ---------------------------------------------------------------------------
# 口径匹配：变量解析与冲突并列
# ---------------------------------------------------------------------------

CALIBER_LABELS = {
    "period_type": "单季/累计口径",
    "value_type": "实绩/预测口径",
    "unit": "单位口径",
}


@dataclass
class VariableResolution:
    accepted: list[Variable] = field(default_factory=list)
    withdrawn: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def resolve_variables(
    variables: list[Variable],
    admitted_evidence: list[Evidence],
    assumptions: dict[str, Decimal] | None = None,
) -> VariableResolution:
    """校验变量来源、统一可转换单位、并列展示冲突而不静默覆盖。

    - 来源证据未准入 → 变量撤回（withdrawn）。
    - 万元/亿元等可转换单位 → 换算为元并记录说明。
    - 同键同期间出现累计 vs 单季、实绩 vs 预测、不可转换的不同单位或不同数值 → 记入 conflicts，不进入基准计算。
    - 用户假设以 provenance=assumption 单独登记，不覆盖事实变量。
    """
    res = VariableResolution()
    admitted_index = {e.evidence_id: e for e in admitted_evidence}
    grouped: dict[tuple[str, str], list[Variable]] = {}

    for raw in variables:
        var = normalize(raw)
        if var.provenance == "evidence" and var.source_evidence_id:
            ev = admitted_index.get(var.source_evidence_id)
            if ev is None:
                res.withdrawn.append(
                    {
                        "variable_key": var.variable_key,
                        "reason": f"来源证据 {var.source_evidence_id} 未准入或被排除，变量撤回",
                    }
                )
                continue
            var.revision = ev.revision
        if var.provenance == "evidence":
            new_value, base_unit, note = convert_unit(var.value, var.unit)
            if note:
                var.value = new_value
                var.unit = base_unit
                res.notes.append(f"{var.variable_key}：{note}")
        grouped.setdefault((var.variable_key, period_key(var.period)), []).append(var)

    for (key, period), group in grouped.items():
        # 实绩、我方预测、一致预期和假设各自检查，不允许把假设重标为预测。
        kinds = {v.value_type for v in group}
        if "actual" in kinds and "forecast" in kinds:
            res.notes.append(f"{key}：实绩与预测并列保留，预测不进入基准事实")
        for kind in sorted(kinds):
            rows = [v for v in group if v.value_type == kind]
            reasons = sorted({reason for v in rows if (reason := invalid_basis(v))})
            for attr, message in (
                ("period_type", "累计与单季或其他期间口径混合"),
                ("unit", "不可转换的单位混合"),
                ("currency", "币种不同"),
                ("consolidation", "合并范围不同"),
                ("segment", "业务分部不同"),
                ("value", "同一口径下数值不一致"),
            ):
                values = {getattr(v, attr) for v in rows}
                if len(values) > 1:
                    reasons.append(message + "：" + " / ".join(sorted(
                        "未注明" if x is None else str(x) for x in values)))
            if reasons:
                res.conflicts.append({
                    "variable_key": key, "period": period, "value_type": kind,
                    "reason": "；".join(reasons),
                    "candidates": [v.model_dump(mode="json") for v in rows],
                })
            else:
                res.accepted.append(rows[0])

    if assumptions:
        for key, value in assumptions.items():
            if "change" in key or "ratio" in key or "pct" in key:
                unit = "比例"
            elif "cny" in key or "profit" in key or "cost" in key or "revenue" in key:
                unit = "元"
            else:
                unit = ""
            res.accepted.append(
                Variable(
                    variable_key=key,
                    value=value,
                    unit=unit,
                    value_type="assumption",
                    provenance="assumption",
                    label=f"用户假设 {key}",
                )
            )
    return res


# ---------------------------------------------------------------------------
# 论断与原文一致性
# ---------------------------------------------------------------------------

ASPECT_KEYWORDS: dict[str, list[str]] = {
    "涨价": ["涨价", "提价", "上调", "价格上涨", "价格大幅上涨", "售价上涨", "报价上调"],
    "降价": ["降价", "下调", "价格下跌"],
    "价格": ["价格", "售价", "报价", "成交价", "均价"],
    "销量": ["销量", "销售量", "出货量", "产量"],
    "收入": ["收入", "营收", "营业收入"],
    "利润": ["利润", "净利", "盈利"],
    "成本": ["成本"],
    "毛利率": ["毛利率"],
    "产能": ["产能", "年产", "生产能力"],
    "分红": ["分红", "派息"],
    "回购": ["回购"],
}

# 论断文本中夹带的记录 ID 属于引用元数据，不参与原文数字比对
ID_TOKEN_RE = re.compile(r"(?:PDF|EVD|SRC|MAT|CASE|RUN|CLM|ORIG|EVSET|GAP|CHK|H)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")


def _strip_ids(text: str) -> str:
    return ID_TOKEN_RE.sub(" ", text)


def quote_supports_claim(claim_text: str, quote: str, pairs=None) -> tuple[bool, list[str]]:
    """检查原文引文能否支持论断。返回 (是否支持, 缺失要素列表)。

    这是程序化底线检查：论断中出现的关键要素与数字必须能在引文中找到对应，
    语义边界不清时由上层转人工复核。
    """
    missing: list[str] = []
    claim_body = _strip_ids(claim_text)
    for aspect, keywords in ASPECT_KEYWORDS.items():
        if any(k in claim_body for k in keywords):
            if not any(k in quote for k in keywords):
                missing.append(aspect)
    if pairs is None:
        from types import SimpleNamespace
        pairs = [(SimpleNamespace(quote=quote), None)]
    missing_numbers = check_numbers(claim_body, pairs)
    missing.extend(scope_issues(claim_body, quote))
    missing.extend(period_issues(claim_body, pairs))
    if missing_numbers:
        missing.append("数字 " + "、".join(missing_numbers))
    return (len(missing) == 0), missing


def verify_claims(
    claim_drafts: list[Any],
    admitted_evidence: list[Evidence],
    task_id: str | None = None,
    sources: dict[str, Source] | None = None,
) -> list[dict[str, Any]]:
    """程序检查：证据 ID 真实存在于授权快照、引文支持论断。

    返回每个论断的核验结果，供上层构造 Claim 记录。
    """
    evidence_index = {e.evidence_id: e for e in admitted_evidence}
    results: list[dict[str, Any]] = []
    for draft in claim_drafts:
        issues: list[str] = []
        if not draft.support_evidence_ids and draft.claim_type != "inferred":
            issues.append("缺少支持证据")
        valid_quotes: list[str] = []
        pairs = []
        for eid in draft.support_evidence_ids:
            ev = evidence_index.get(eid)
            if ev is None:
                issues.append(f"引用证据 {eid} 不存在或未准入")
                continue
            if draft.claim_type == "inferred":
                # 推断类论断只校验证据真实存在，不要求引文字面覆盖推断结论
                continue
            valid_quotes.append(ev.quote or "")
            pairs.append((ev, (sources or {}).get(ev.source_id)))
        # 综合论断可同时引用多条证据：要素与数字须能在所引证据原文的并集中找到
        if draft.claim_type != "inferred" and valid_quotes:
            ok, missing = quote_supports_claim(draft.text, "\n".join(valid_quotes), pairs)
            if not ok:
                issues.append(f"引用证据原文未支持论断要素：{'、'.join(missing)}")
        results.append(
            {
                "task_id": task_id,
                "text": draft.text,
                "claim_type": draft.claim_type,
                "support_evidence_ids": list(draft.support_evidence_ids),
                "oppose_evidence_ids": list(draft.oppose_evidence_ids),
                "issues": issues,
                "verified": len(issues) == 0,
                "human_review": len(issues) > 0,
            }
        )
    return results
