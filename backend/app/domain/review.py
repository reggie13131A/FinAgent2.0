"""审查规则：把不可绕过的领域底线编码成可单测的纯函数。"""
from __future__ import annotations

from typing import Any

from .schemas import Calculation, Review, Snapshot

RULES: dict[str, str] = {
    "R-ADM-001": "证据必须通过准入（身份、当时可知、版本、定位、独立性、口径）",
    "R-QUOTE-001": "模型摘要必须回到原文；引文不支持论断时不得标为已核实",
    "R-SCEN-001": "情景计算成立不等于市场事实已证实，用户假设不得写成已发生事实",
    "R-CALC-001": "缺少公式输入不产生结果，只展示缺口原因",
    "R-SINGLE-001": "单源或推算须标待核验并说明原因，推算另挂公式",
    "R-CONFLICT-001": "存在冲突时并列展示，无法裁决的值禁止进入基准计算",
    "R-QUANT-001": "量化结果非 ok 时不得展示收益数值；模型生成的百分数不得入库",
    "R-DEP-001": "证据失效必须传到成稿：复核并撤销不再成立的数字与文本",
    "R-REWRITE-001": "单段改写只重写选定 block_id，其他段落文本与编号不变",
    "R-AUDIT-001": "正式交付须通过 Skill 2.4 门禁（B1–B28，含三表模型 B28）；未通过时返回 blocked 并列出真实校验原因",
    "R-TIME-001": "截止时刻之后公开的材料不可见；修订后数据不得倒填历史",
    "R-BUDGET-001": "全图共享预算，补证与重试均计入；达到上限即有限结束",
}

_issue_seq = 0


def next_issue_id() -> str:
    global _issue_seq
    _issue_seq += 1
    return f"ISS-{_issue_seq:04d}"


def reset_issue_seq() -> None:
    global _issue_seq
    _issue_seq = 0


def make_issue(
    rule_no: str,
    object_id: str,
    reason: str,
    impact: str = "warn",
    resolution: str = "",
    affected_blocks: list[str] | None = None,
    meta: dict[str, Any] | None = None,
) -> Review:
    return Review(
        issue_id=next_issue_id(),
        rule_no=rule_no,
        object_id=object_id,
        impact=impact,  # type: ignore[arg-type]
        reason=reason,
        resolution=resolution,
        affected_blocks=affected_blocks or [],
        meta=meta or {},
    )


def review_calculations(calculations: list[Calculation]) -> list[Review]:
    issues: list[Review] = []
    for calc in calculations:
        if calc.output is None:
            issues.append(
                make_issue(
                    "R-CALC-001",
                    calc.calc_id,
                    f"{calc.label or calc.formula} 未产生结果：{calc.missing_reason or '缺少输入'}",
                    impact="warn",
                    resolution="展示缺口与所需材料，不填补数值",
                )
            )
    return issues


def review_claim_verifications(results: list[dict[str, Any]]) -> list[Review]:
    issues: list[Review] = []
    for idx, item in enumerate(results):
        if not item.get("verified"):
            issues.append(
                make_issue(
                    "R-QUOTE-001",
                    f"CLAIM-{idx + 1:02d}",
                    "；".join(item.get("issues", [])) or "论断未通过原文核验",
                    impact="block",
                    resolution="拒绝该论断并转人工复核，不标为已核实",
                )
            )
    return issues


def review_single_source(independent_source_count: int, has_inferred: bool = False) -> list[Review]:
    issues: list[Review] = []
    if independent_source_count <= 1:
        issues.append(
            make_issue(
                "R-SINGLE-001",
                "EVIDENCE-SET",
                f"可用独立来源仅 {independent_source_count} 个，相关事实标为待核验",
                impact="warn",
                resolution="在结论与正文标注待核验及原因；补充独立来源后再确认",
            )
        )
    if has_inferred:
        issues.append(
            make_issue(
                "R-SINGLE-001",
                "INFERRED",
                "存在推算结论，已另挂公式",
                impact="info",
                resolution="推算值与披露事实分开标注，公式可复算",
            )
        )
    return issues


def review_scenario_language(blocks: list[Any]) -> list[Review]:
    """情景结论中若出现把假设写成已发生事实的措辞，直接阻断。"""
    banned = ["已经上涨", "已上涨至", "利润已经达到", "已实现增长", "事实上涨"]
    issues: list[Review] = []
    for block in blocks:
        text = getattr(block, "text_template", "")
        for phrase in banned:
            if phrase in text:
                issues.append(
                    make_issue(
                        "R-SCEN-001",
                        block.block_id,
                        f"情景段落使用了已发生事实措辞：{phrase}",
                        impact="block",
                        resolution="改写为带前提的情景表述，并标注“用户假设”",
                        affected_blocks=[block.block_id],
                    )
                )
    return issues


def review_conflicts(conflicts: list[dict[str, Any]]) -> list[Review]:
    return [
        make_issue(
            "R-CONFLICT-001",
            c.get("variable_key", "UNKNOWN"),
            f"口径冲突：{c.get('reason', '')}",
            impact="warn",
            resolution="并列展示冲突候选值，不进入基准计算",
        )
        for c in conflicts
    ]


def review_quant(quant: dict[str, Any] | None) -> list[Review]:
    if not quant:
        return []
    status = quant.get("status")
    if status in (None, "not_requested", "ok"):
        return []
    return [
        make_issue(
            "R-QUANT-001",
            quant.get("request_id", "QUANT"),
            f"量化验证未产出可用结果（{status}）：{quant.get('reason', '')}",
            impact="warn",
            resolution="标为缺口并显示原因，不展示收益数值；基本面结果不受影响",
        )
    ]


def review_exclusions(exclusion_notes: list[str], affected_blocks: list[str]) -> list[Review]:
    return [
        make_issue(
            "R-DEP-001",
            "EXCLUSION",
            note,
            impact="block",
            resolution="撤销依赖该来源的数字与文本，重新计算或置空并说明原因",
            affected_blocks=affected_blocks,
        )
        for note in exclusion_notes
    ]


# 正式交付门禁已迁移至 app.skill24（真实运行 Skill 2.4 validate_report.py）
