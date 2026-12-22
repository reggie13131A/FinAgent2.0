"""渲染层：验证卡、章节报告与 Word 共用同一份冻结快照、引用映射和数值白名单。

段落模板占位符：
- {v:variable_key}      变量值（带单位）
- {pctv:variable_key}   变量按百分数展示
- {c:calc_id}           计算结果（带单位）
- {pctc:calc_id}        计算结果按百分数展示
- {wanc:calc_id}        计算结果换算为万元
- {wana:key}            用户假设换算为万元
- {e:evidence_id}       证据引用角标 [E1]
未登记的关键数字或未准入证据一律无法解析，阻断成稿与导出。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from .domain.finance import display, display_percent
from .domain.schemas import CHAPTER_ORDER, CHAPTER_TITLES, Block, Calculation, Evidence, Snapshot, Variable

PLACEHOLDER_RE = re.compile(r"\{(v|pctv|wanv|c|pctc|wanc|wana|pcta|e):([^{}]+)\}")
MARKER_RE = re.compile(r"\[(E\d+)\]")


class ExportCheckError(Exception):
    """导出回读校验失败：不产出残缺文件。"""


def fmt_number(value: Decimal, unit: str = "") -> str:
    if value == value.to_integral_value() and abs(value) >= Decimal(1000):
        text = f"{value:,.0f}"
    else:
        text = display(value, 2)
    return f"{text} {unit}".strip() if unit else text


def fmt_money_adaptive(value: Decimal, unit: str = "元") -> str:
    """金额自适应展示：绝对值小于 1 万元时以元展示，避免小金额被舍入成 0 万元。"""
    if abs(value) < Decimal(10000):
        return fmt_number(value, unit or "元")
    return fmt_number(value / Decimal(10000), "万元")


@dataclass
class RenderContext:
    variables: dict[str, Variable]
    calcs: dict[str, Calculation]
    evidence: dict[str, Evidence]
    citation_map: dict[str, str]
    marker_of: dict[str, str]
    assumptions: dict[str, Decimal]
    sources_by_id: dict[str, Any] = field(default_factory=dict)


@dataclass
class RenderedBlock:
    block_id: str
    kind: str
    title: str
    text: str
    chapter: str | None = None
    refs: list[dict[str, Any]] = field(default_factory=list)
    claim_ids: list[str] = field(default_factory=list)
    hypothesis_ids: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "kind": self.kind,
            "title": self.title,
            "text": self.text,
            "chapter": self.chapter,
            "refs": self.refs,
            "claim_ids": self.claim_ids,
            "hypothesis_ids": self.hypothesis_ids,
            "issues": self.issues,
        }


def build_citation_map(evidence: list[Evidence]) -> tuple[dict[str, str], dict[str, str]]:
    """按证据 ID 稳定排序生成角标 E1..En。只包含已准入证据。"""
    admitted = sorted([e for e in evidence if e.admission_status == "admitted"], key=lambda e: e.evidence_id)
    citation_map: dict[str, str] = {}
    marker_of: dict[str, str] = {}
    for idx, ev in enumerate(admitted, start=1):
        marker = f"E{idx}"
        citation_map[marker] = ev.evidence_id
        marker_of[ev.evidence_id] = marker
    return citation_map, marker_of


def build_context(snapshot: Snapshot) -> RenderContext:
    variables: dict[str, Variable] = {}
    for var in snapshot.variables:
        if var.provenance == "assumption" or var.variable_key not in variables:
            variables[var.variable_key] = var
    calcs = {c.calc_id: c for c in snapshot.calculations}
    evidence = {e.evidence_id: e for e in snapshot.evidence if e.admission_status == "admitted"}
    citation_map = dict(snapshot.citation_map)
    marker_of = {v: k for k, v in citation_map.items()}
    assumptions = {k: Decimal(str(v)) for k, v in snapshot.assumptions.items()}
    sources = {s.source_id: s for s in snapshot.sources}
    return RenderContext(
        variables=variables,
        calcs=calcs,
        evidence=evidence,
        citation_map=citation_map,
        marker_of=marker_of,
        assumptions=assumptions,
        sources_by_id=sources,
    )


def _fmt_var(var: Variable) -> str:
    return fmt_number(var.value, var.unit)


def render_block(block: Block, ctx: RenderContext) -> RenderedBlock:
    refs: list[dict[str, Any]] = []
    issues: list[str] = []

    def replace(match: re.Match[str]) -> str:
        kind, key = match.group(1), match.group(2).strip()
        if kind in {"v", "pctv", "wanv"}:
            var = ctx.variables.get(key)
            if var is None:
                issues.append(f"unresolved:variable:{key}")
                return f"⟦未解析变量 {key}⟧"
            if kind == "pctv":
                text = display_percent(var.value)
            elif kind == "wanv":
                text = fmt_number(var.value / Decimal(10000), "万元")
            else:
                text = _fmt_var(var)
            refs.append(
                {
                    "kind": "variable",
                    "id": key,
                    "display": text,
                    "label": var.label or key,
                    "provenance": var.provenance,
                    "value_type": var.value_type,
                    "evidence_id": var.source_evidence_id,
                    "calc_id": var.calc_id,
                    "revision": var.revision,
                    "unit": var.unit,
                }
            )
            return text
        if kind in {"c", "pctc", "wanc"}:
            calc = ctx.calcs.get(key)
            if calc is None:
                issues.append(f"unresolved:calc:{key}")
                return f"⟦未解析计算 {key}⟧"
            if calc.output is None:
                reason = calc.missing_reason or "缺少输入"
                text = f"未知（{reason}）"
                refs.append({"kind": "calc", "id": key, "display": text, "label": calc.label, "missing": True, "reason": reason})
                issues.append(f"calc_missing:{key}")
                return text
            if kind == "pctc":
                text = display_percent(calc.output)
            elif kind == "wanc":
                text = fmt_money_adaptive(calc.output, calc.unit or "元")
            else:
                text = fmt_number(calc.output, calc.unit)
            refs.append(
                {
                    "kind": "calc",
                    "id": key,
                    "display": text,
                    "label": calc.label,
                    "formula": calc.formula,
                    "formula_version": calc.formula_version,
                    "missing": False,
                    "inputs": [i.model_dump(mode="json") for i in calc.inputs],
                }
            )
            return text
        if kind == "wana":
            value = ctx.assumptions.get(key)
            if value is None:
                issues.append(f"unresolved:assumption:{key}")
                return f"⟦未解析假设 {key}⟧"
            text = fmt_number(value / Decimal(10000), "万元")
            refs.append({"kind": "assumption", "id": key, "display": text, "label": f"用户假设 {key}"})
            return text
        if kind == "pcta":
            value = ctx.assumptions.get(key)
            if value is None:
                issues.append(f"unresolved:assumption:{key}")
                return f"⟦未解析假设 {key}⟧"
            text = display_percent(value)
            refs.append({"kind": "assumption", "id": key, "display": text, "label": f"用户假设 {key}"})
            return text
        if kind == "e":
            ev = ctx.evidence.get(key)
            if ev is None:
                issues.append(f"unresolved:evidence:{key}")
                return f"⟦未准入证据 {key}⟧"
            marker = ctx.marker_of.get(key)
            if not marker:
                issues.append(f"unresolved:marker:{key}")
                return f"⟦无角标证据 {key}⟧"
            refs.append(
                {
                    "kind": "evidence",
                    "id": key,
                    "marker": marker,
                    "display": f"[{marker}]",
                    "quote": ev.quote,
                    "source_id": ev.source_id,
                }
            )
            return f"[{marker}]"
        return match.group(0)

    text = PLACEHOLDER_RE.sub(replace, block.text_template)
    return RenderedBlock(
        block_id=block.block_id,
        kind=block.kind,
        title=block.title,
        text=text,
        chapter=block.chapter,
        refs=refs,
        claim_ids=list(block.claim_ids),
        hypothesis_ids=list(block.hypothesis_ids),
        issues=issues,
    )


def render_blocks(snapshot: Snapshot, ctx: RenderContext | None = None) -> list[RenderedBlock]:
    ctx = ctx or build_context(snapshot)
    return [render_block(block, ctx) for block in snapshot.blocks]


def _risk_to_block_text(snapshot: Snapshot) -> list[dict[str, Any]]:
    out = []
    for risk in snapshot.risks:
        out.append(
            {
                "risk_id": risk.risk_id,
                "horizon": risk.horizon,
                "description": risk.description,
                "hypothesis_id": risk.hypothesis_id,
                "threshold_key": risk.threshold_key,
                "threshold_value": str(risk.threshold_value) if risk.threshold_value is not None else None,
                "impact_path": risk.impact_path,
                "verify_event": risk.verify_event,
                "opposite_evidence_ids": risk.opposite_evidence_ids,
            }
        )
    return out


def chart_data(snapshot: Snapshot) -> dict[str, Any] | None:
    """图表数据与正文共用同一份 calc/variable 记录，不另存数字。"""
    calcs = {c.calc_id: c for c in snapshot.calculations}
    base_profit = calcs.get("CALC-BASE-PROFIT")
    scn_profit = calcs.get("CALC-SCN-PROFIT")
    if base_profit and scn_profit and base_profit.output is not None and scn_profit.output is not None:
        categories = ["基期", "情景（用户假设）"]
        profit_series = [float(base_profit.output / Decimal(10000)), float(scn_profit.output / Decimal(10000))]
        payload: dict[str, Any] = {
            "type": "bar",
            "unit": "万元",
            "categories": categories,
            "series": [{"name": "简化经营利润", "values": profit_series, "refs": ["CALC-BASE-PROFIT", "CALC-SCN-PROFIT"]}],
            "note": "情景值以用户假设成立为前提，不代表已发生事实",
        }
        target = calcs.get("CALC-TARGET")
        if target and target.output is not None:
            payload["reference_lines"] = [
                {"name": "目标利润", "value": float(target.output / Decimal(10000)), "unit": "万元", "ref": "CALC-TARGET"},
                {"name": "临界售价", "value": float(calcs["CALC-THRESHOLD-PRICE"].output) if calcs.get("CALC-THRESHOLD-PRICE") and calcs["CALC-THRESHOLD-PRICE"].output is not None else None, "unit": "元/件", "ref": "CALC-THRESHOLD-PRICE"},
            ]
        return payload
    sens = calcs.get("CALC-SENS-GROWTH")
    total = calcs.get("CALC-SENS-REV")
    if sens and total and sens.output is not None and total.output is not None:
        base_revenue = next((i.value for i in total.inputs if i.key == "base_revenue"), None)
        if base_revenue is not None:
            return {
                "type": "bar",
                "unit": "元",
                "categories": ["基期收入", "情景收入（用户假设）"],
                "series": [
                    {
                        "name": "营业收入",
                        "values": [float(base_revenue), float(total.output)],
                        "refs": ["CALC-SENS-REV"],
                    }
                ],
                "note": "收入敏感性情景以公司实际成交价变化假设成立为前提",
            }
    return None


def render_snapshot(snapshot: Snapshot) -> dict[str, Any]:
    ctx = build_context(snapshot)
    rendered = render_blocks(snapshot, ctx)
    blocks_by_id = {b.block_id: b for b in rendered}

    # 双向引用索引
    citations: list[dict[str, Any]] = []
    for marker, eid in ctx.citation_map.items():
        ev = ctx.evidence.get(eid)
        if ev is None:
            continue
        src = ctx.sources_by_id.get(ev.source_id)
        cited_in = [b.block_id for b in rendered if any(r.get("kind") == "evidence" and r.get("id") == eid for r in b.refs)]
        citations.append(
            {
                "marker": marker,
                "evidence_id": eid,
                "quote": ev.quote,
                "locator": ev.locator.model_dump(mode="json"),
                "period": ev.period,
                "metric": ev.metric,
                "available_at": ev.available_at.isoformat() if ev.available_at else None,
                "version_note": ev.source_version_note,
                "admission_reason": ev.admission_reason,
                "source_id": ev.source_id,
                "publisher": src.publisher if src else "",
                "source_title": src.title if src else "",
                "doc_type": src.doc_type if src else "",
                "disclosed_at": src.disclosed_at.isoformat() if src and src.disclosed_at else None,
                "revised_at": src.revised_at.isoformat() if src and src.revised_at else None,
                "url": src.url if src else None,
                "simulated": src.simulated if src else False,
                "cited_in": cited_in,
            }
        )

    cards: dict[str, list[dict[str, Any]]] = {}
    for rb in rendered:
        cards.setdefault(rb.kind, []).append(rb.to_dict())

    chapters: list[dict[str, Any]] = []
    for ch in CHAPTER_ORDER:
        ch_blocks = [b.to_dict() for b in rendered if b.chapter == ch]
        if ch_blocks:
            chapters.append({"id": ch, "title": CHAPTER_TITLES.get(ch, ch), "blocks": ch_blocks})

    numbers: list[dict[str, Any]] = []
    for calc in snapshot.calculations:
        numbers.append(
            {
                "kind": "calc",
                "id": calc.calc_id,
                "label": calc.label,
                "formula": calc.formula,
                "formula_version": calc.formula_version,
                "value": str(calc.output) if calc.output is not None else None,
                "unit": calc.unit,
                "display": (
                    (
                        display_percent(calc.output)
                        if calc.display == "percent"
                        else fmt_money_adaptive(calc.output, calc.unit or "元")
                        if calc.display == "money"
                        else fmt_number(calc.output, calc.unit)
                    )
                    if calc.output is not None
                    else f"未知（{calc.missing_reason or '缺少输入'}）"
                ),
                "missing_reason": calc.missing_reason,
                "scenario": calc.scenario,
                "inputs": [i.model_dump(mode="json") for i in calc.inputs],
                "display_kind": calc.display,
            }
        )
    for var in snapshot.variables:
        numbers.append(
            {
                "kind": "variable",
                "id": var.variable_key,
                "label": var.label,
                "value": str(var.value),
                "unit": var.unit,
                "display": _fmt_var(var),
                "provenance": var.provenance,
                "value_type": var.value_type,
                "evidence_id": var.source_evidence_id,
                "calc_id": var.calc_id,
                "revision": var.revision,
                "period": var.period,
            }
        )

    return {
        "schema_version": snapshot.schema_version,
        "version_id": snapshot.version_id,
        "case_id": snapshot.case_id,
        "parent_version_id": snapshot.parent_version_id,
        "mode": snapshot.mode,
        "created_at": snapshot.created_at.isoformat(),
        "as_of": snapshot.as_of.isoformat(),
        "subject": snapshot.subject.model_dump(mode="json"),
        "question": snapshot.question,
        "depth": snapshot.depth,
        "chapters": snapshot.chapters,
        "collect_only": snapshot.collect_only,
        "research_status": snapshot.research_status,
        "audit_status": snapshot.audit_status,
        "audit_details": snapshot.audit_details,
        "check_status": snapshot.check_status,
        "check_details": snapshot.check_details,
        "status_labels": {
            "run": "运行状态见 /api/runs",
            "research": {"complete": "研究完整", "partial": "部分结论", "insufficient": "资料不足"}[snapshot.research_status],
            "audit": {"not_run": "正式交付审计未运行", "blocked": "正式交付被阻断", "passed": "正式交付审计通过"}[snapshot.audit_status],
        },
        "blocks": [b.to_dict() for b in rendered],
        "cards": cards,
        "chapters_view": chapters,
        "citations": citations,
        "numbers": numbers,
        "chart": chart_data(snapshot),
        "hypotheses": [h.model_dump(mode="json") for h in snapshot.hypotheses],
        "claims": [c.model_dump(mode="json") for c in snapshot.claims],
        "risks": _risk_to_block_text(snapshot),
        "gaps": [g.model_dump(mode="json") for g in snapshot.gaps],
        "next_checks": [n.model_dump(mode="json") for n in snapshot.next_checks],
        "reviews": [
            {**r.model_dump(mode="json"), "rule_text": _rule_text(r.rule_no)} for r in snapshot.reviews
        ],
        "change_summary": snapshot.change_summary,
        "assumptions": {k: str(v) for k, v in snapshot.assumptions.items()},
        "quant": snapshot.quant,
        "usage": snapshot.usage,
        "exclusion_notes": snapshot.exclusion_notes,
        "model_config_id": snapshot.model_config_id,
        "rule_version": snapshot.rule_version,
        "skill_version": snapshot.skill_version,
        "rewritten_block_ids": snapshot.rewritten_block_ids,
        "evidence_count": len([e for e in snapshot.evidence if e.admission_status == "admitted"]),
        "rejected_evidence": [
            {
                "evidence_id": e.evidence_id,
                "source_id": e.source_id,
                "reason": e.admission_reason,
                "quote": e.quote,
            }
            for e in snapshot.evidence
            if e.admission_status != "admitted"
        ],
    }


def format_calc_value(calc: "Calculation | None", value: Decimal | None) -> str:
    """按计算的展示类型格式化数值（供版本差异与变化说明复用）。"""
    if value is None:
        return "未知"
    if calc is not None and calc.display == "percent":
        return display_percent(value)
    if calc is not None and calc.display == "money":
        return fmt_money_adaptive(value, calc.unit or "元")
    return fmt_number(value, calc.unit if calc else "")


def _rule_text(rule_no: str) -> str:
    from .domain.review import RULES

    return RULES.get(rule_no, "")


def diff_snapshots(old: Snapshot, new: Snapshot) -> dict[str, Any]:
    """版本差异：分开标记用户调整、新披露、规则变化、计算差异与文本变化。"""
    old_calcs = {c.calc_id: c for c in old.calculations}
    new_calcs = {c.calc_id: c for c in new.calculations}
    calc_diffs = []
    for cid in sorted(set(old_calcs) | set(new_calcs)):
        o, n = old_calcs.get(cid), new_calcs.get(cid)
        ov = o.output if o else None
        nv = n.output if n else None
        if ov != nv or (o is None) != (n is None):
            calc_diffs.append(
                {
                    "calc_id": cid,
                    "label": (n or o).label if (n or o) else cid,
                    "old": str(ov) if ov is not None else None,
                    "new": str(nv) if nv is not None else None,
                    "delta": str(nv - ov) if (ov is not None and nv is not None) else None,
                    "unit": (n or o).unit if (n or o) else "",
                    "missing_reason": n.missing_reason if n and nv is None else None,
                    "old_display": format_calc_value(o, ov),
                    "new_display": format_calc_value(n, nv),
                }
            )
    old_assumptions = {k: str(v) for k, v in old.assumptions.items()}
    new_assumptions = {k: str(v) for k, v in new.assumptions.items()}
    assumption_diffs = []
    for key in sorted(set(old_assumptions) | set(new_assumptions)):
        if old_assumptions.get(key) != new_assumptions.get(key):
            assumption_diffs.append({"key": key, "old": old_assumptions.get(key), "new": new_assumptions.get(key)})
    old_ev = {e.evidence_id for e in old.evidence if e.admission_status == "admitted"}
    new_ev = {e.evidence_id for e in new.evidence if e.admission_status == "admitted"}
    old_blocks = {b.block_id: b.text_template for b in old.blocks}
    new_blocks = {b.block_id: b.text_template for b in new.blocks}
    block_diffs = []
    for bid in sorted(set(old_blocks) | set(new_blocks)):
        if old_blocks.get(bid) != new_blocks.get(bid):
            block_diffs.append({"block_id": bid, "old": old_blocks.get(bid), "new": new_blocks.get(bid)})
    return {
        "old_version_id": old.version_id,
        "new_version_id": new.version_id,
        "user_adjustments": assumption_diffs,
        "new_evidence": sorted(new_ev - old_ev),
        "removed_evidence": sorted(old_ev - new_ev),
        "calc_diffs": calc_diffs,
        "block_diffs": block_diffs,
        "change_summary": new.change_summary,
        "research_status": {"old": old.research_status, "new": new.research_status},
        "rule_changed": old.rule_version != new.rule_version or old.skill_version != new.skill_version,
    }


# ---------------------------------------------------------------------------
# Word 工作底稿
# ---------------------------------------------------------------------------


def to_docx(snapshot: Snapshot, out_path: str | Path) -> Path:
    """按已保存快照生成工作底稿，生成后回读校验；失败不留下残缺文件。"""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    view = render_snapshot(snapshot)
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()

    # 封面
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("研究工作底稿")
    run.bold = True
    run.font.size = Pt(26)
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.add_run(snapshot.question)
    doc.add_paragraph("")
    meta_rows = [
        ("公司", f"{snapshot.subject.name}（{snapshot.subject.market}:{snapshot.subject.ticker}）"),
        ("数据截止日", snapshot.as_of.isoformat()),
        ("版本", snapshot.version_id),
        ("业务模式", snapshot.mode),
        ("研究状态", view["status_labels"]["research"]),
        ("正式交付审计", view["status_labels"]["audit"]),
        ("规则与 Skill 版本", f"{snapshot.rule_version} / {snapshot.skill_version}"),
        ("模型配置", snapshot.model_config_id),
        ("文件性质", "工作底稿（非正式交付文件）"),
    ]
    doc.add_paragraph("表1 版本与口径信息")
    table = doc.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    for key, value in meta_rows:
        cells = table.add_row().cells
        cells[0].text = key
        cells[1].text = value

    # 正文块
    current_section = None
    for block in view["blocks"]:
        heading = block["title"] or _default_title(block["kind"])
        if heading != current_section:
            doc.add_heading(heading, level=1)
            current_section = heading
        p = doc.add_paragraph()
        _add_text_with_markers(p, block["text"])

    # 图表附录：由 skill charts 从快照数据生成，按报告章节归位（供 B26/B27/B15 校验）
    charts: list[dict[str, Any]] = []
    try:
        from .skill_charts import generate_charts

        charts = generate_charts(snapshot, path.parent / "figs")
    except Exception:
        charts = []
    if charts:
        doc.add_heading("附录：图表与情景测算", level=1)
        current_chapter = None
        fig_no = 0
        for chart in charts:
            if chart["chapter"] != current_chapter:
                chapter_p = doc.add_paragraph()
                chapter_run = chapter_p.add_run(chart["chapter"])
                chapter_run.bold = True
                chapter_run.font.size = Pt(14)
                current_chapter = chart["chapter"]
            doc.add_picture(chart["path"], width=Cm(14.5))
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            fig_no += 1
            cap = doc.add_paragraph(f"图{fig_no} {chart['caption']}")
            cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
            doc.add_paragraph(f"资料来源：{chart['source']}")

    # 双向来源索引（表题在章节标题之前，避免被来源索引段落区排除）
    if view["citations"]:
        doc.add_paragraph("表2 来源索引（角标 → 原文）")
    doc.add_heading("来源索引（角标 → 原文）", level=1)
    if view["citations"]:
        cite_table = doc.add_table(rows=1, cols=5)
        cite_table.style = "Table Grid"
        header = cite_table.rows[0].cells
        for i, text in enumerate(["角标", "来源与原文", "定位", "可用时间", "引用段落"]):
            header[i].text = text
        for c in view["citations"]:
            cells = cite_table.add_row().cells
            cells[0].text = f"[{c['marker']}]"
            cells[1].text = f"{c['source_title']}（{c['publisher']}）\n{c['quote']}"
            loc = c["locator"]
            loc_parts = [loc.get("locator_type", "")]
            if loc.get("page"):
                loc_parts.append(f"第 {loc['page']} 页")
            if loc.get("table"):
                loc_parts.append(f"表：{loc['table']}")
            if loc.get("cell"):
                loc_parts.append(f"单元格：{loc['cell']}")
            cells[2].text = " / ".join(loc_parts) + (f"\n{c['version_note']}" if c["version_note"] else "")
            cells[3].text = c["available_at"] or ""
            cells[4].text = "、".join(c["cited_in"]) or "（未在正文引用）"
    else:
        doc.add_paragraph("本版本没有已准入证据。")

    doc.add_heading("段落索引（段落 → 角标）", level=1)
    for block in view["blocks"]:
        markers = sorted({r["marker"] for r in block["refs"] if r.get("kind") == "evidence"})
        doc.add_paragraph(f"{block['block_id']}（{block['title'] or block['kind']}）：{'、'.join(markers) if markers else '无外部引用'}")

    # 缺口与审查
    doc.add_heading("缺口、审查与变化说明", level=1)
    if view["gaps"]:
        for gap in view["gaps"]:
            doc.add_paragraph(f"[{gap['gap_id']}] {gap['description']}（所需材料：{gap.get('needed_material') or '未注明'}）")
    else:
        doc.add_paragraph("未登记关键缺口。")
    for review in view["reviews"]:
        doc.add_paragraph(f"[{review['rule_no']}] {review['object_id']}：{review['reason']}（处理：{review['resolution']}）")
    for change in view["change_summary"]:
        doc.add_paragraph(f"变化：{_change_text(change)}")

    # 页脚底稿标识 + 页码
    footer_p = doc.sections[0].footer.paragraphs[0]
    footer_p.text = f"工作底稿 · {snapshot.case_id} · {snapshot.version_id} · 仅工作底稿，非正式交付文件 · 第 "
    _add_page_number(footer_p)

    doc.save(str(path))

    # 回读校验：标题、版本、正文块、数字、引用与图表
    problems = verify_docx(path, snapshot, view, expected_figures=len(charts))
    if problems:
        try:
            path.unlink()
        except OSError:
            pass
        raise ExportCheckError("；".join(problems))
    return path


def _add_text_with_markers(paragraph: Any, text: str) -> None:
    pos = 0
    for match in MARKER_RE.finditer(text):
        if match.start() > pos:
            paragraph.add_run(text[pos : match.start()])
        run = paragraph.add_run(match.group(0))
        run.font.superscript = True
        pos = match.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])


def _add_page_number(paragraph: Any) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_end)
    paragraph.add_run(" 页")


def _default_title(kind: str) -> str:
    return {
        "answer": "结论",
        "support": "支持证据与事实",
        "counter": "反证与反方证据",
        "unknown": "未知与缺口",
        "calc": "计算与阈值",
        "risk": "风险",
        "next_check": "下次核验",
        "chapter": "章节",
        "note": "说明",
        "summary": "摘要",
    }.get(kind, "正文")


def _change_text(change: dict[str, Any]) -> str:
    t = change.get("type")
    if t == "user_adjustment":
        return f"用户调整 {change.get('key')}：{change.get('old')} → {change.get('new')}（情景变化，不改变事实记录）"
    if t == "new_disclosure":
        return f"新披露：{change.get('description') or change.get('evidence_id')}"
    if t == "exclusion":
        return f"排除来源：{change.get('description') or change.get('source_id')}"
    if t == "calc_delta":
        return f"计算差异 {change.get('label')}：{change.get('old_display')} → {change.get('new_display')}（差额 {change.get('delta_display') or '不适用'}）"
    if t == "rewrite":
        return f"单段改写：{change.get('block_id')}（其余段落不变）"
    if t == "rule":
        return f"规则变化：{change.get('description')}"
    return str(change)


def verify_docx(
    path: Path, snapshot: Snapshot, view: dict[str, Any] | None = None, expected_figures: int = 0
) -> list[str]:
    from docx import Document

    view = view or render_snapshot(snapshot)
    doc = Document(str(path))
    paragraphs = [p.text for p in doc.paragraphs]
    table_text = []
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                table_text.append(cell.text)
    footer_text = [p.text for section in doc.sections for p in section.footer.paragraphs]
    all_text = "\n".join(paragraphs + table_text + footer_text)
    normalized = re.sub(r"\s+", "", all_text)
    problems: list[str] = []
    for required in ["研究工作底稿", snapshot.version_id, snapshot.case_id, snapshot.subject.name]:
        if required not in all_text:
            problems.append(f"回读缺少必需内容：{required}")
    for block in view["blocks"]:
        for issue in block["issues"]:
            if issue.startswith("unresolved"):
                problems.append(f"段落 {block['block_id']} 存在未解析引用：{issue}")
        block_norm = re.sub(r"\s+", "", block["text"])
        if block_norm and block_norm not in normalized:
            problems.append(f"段落 {block['block_id']} 正文回读不一致")
    for citation in view["citations"]:
        if f"[{citation['marker']}]" not in all_text:
            problems.append(f"引用角标 [{citation['marker']}] 未出现在导出文件")
    if expected_figures:
        if len(doc.inline_shapes) < expected_figures:
            problems.append(f"图表回读不一致：应有 {expected_figures} 张图，实际 {len(doc.inline_shapes)} 张")
        caption_nos = [int(m.group(1)) for p in paragraphs if (m := re.match(r"^图\s*(\d+)\s", p))]
        if len(caption_nos) < expected_figures or caption_nos[:expected_figures] != list(range(1, expected_figures + 1)):
            problems.append("图表编号回读不一致：图题未按 1..N 连续编号")
        for idx, p in enumerate(paragraphs):
            if re.match(r"^图\s*\d+\s", p):
                nxt = paragraphs[idx + 1] if idx + 1 < len(paragraphs) else ""
                if not nxt.startswith(("资料来源", "数据来源", "注")):
                    problems.append(f"图题缺少紧随其后的资料来源行：{p[:24]}")
    return problems
