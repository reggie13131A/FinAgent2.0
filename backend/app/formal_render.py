"""正式公司研报 DOCX：与研究工作底稿分离的标准版式、S# 引用和回读校验。"""
from __future__ import annotations

import importlib.util
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .domain.metrics import baseline
from .domain.schemas import Snapshot
from .render import ExportCheckError, MARKER_RE, fmt_money_adaptive, fmt_number, render_snapshot
from .skill24 import skill24_root, write_ledgers

_FORMAL_CHAPTERS = [
    ("company", "一、公司质地", "公司事实与业务结构"),
    ("thesis", "二、投资逻辑与驱动链", "投资逻辑与关键假设"),
    ("financials", "三、财务与情景测算", "财务表现与估值边界"),
    ("risks", "四、风险与反证", "风险因素与研究边界"),
    ("conclusion", "五、核心结论", "核心结论与核验计划"),
]
_KIND_CHAPTER = {
    "answer": "conclusion",
    "summary": "conclusion",
    "support": "company",
    "counter": "risks",
    "unknown": "risks",
    "calc": "financials",
    "risk": "risks",
    "next_check": "conclusion",
}
_BUILDER_MODULE: Any = None


def _builder_module() -> Any:
    global _BUILDER_MODULE
    if _BUILDER_MODULE is not None:
        return _BUILDER_MODULE
    path = skill24_root() / "scripts" / "build_report_template.py"
    if not path.exists():
        raise ExportCheckError(f"正式报告排版组件不存在：{path}")
    scripts_dir = str(path.parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    spec = importlib.util.spec_from_file_location("skill24_report_template", path)
    if spec is None or spec.loader is None:
        raise ExportCheckError("正式报告排版组件无法加载")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _BUILDER_MODULE = module
    return module


def _to_s(text: str) -> str:
    return MARKER_RE.sub(lambda m: f"[S{m.group(1)[1:]}]", text)


def _citation_evidence_order(snapshot: Snapshot) -> list[str]:
    original = sorted(snapshot.citation_map.items(), key=lambda kv: int(str(kv[0])[1:]) if str(kv[0])[1:].isdigit() else 0)
    needed = {v.source_evidence_id for v in snapshot.variables if v.source_evidence_id}
    for b in snapshot.blocks:
        needed.update(b.evidence_ids)
    for c in snapshot.claims:
        needed.update(c.support_evidence_ids)
    for h in snapshot.hypotheses:
        needed.update(h.support_evidence_ids)
    for e in snapshot.evidence:
        if "同行估值|" in e.quote:
            needed.add(e.evidence_id)
    return [eid for _, eid in original if eid in needed] + [eid for _, eid in original if eid not in needed]


def _marker_of(snapshot: Snapshot) -> dict[str, str]:
    return {eid: f"S{idx}" for idx, eid in enumerate(_citation_evidence_order(snapshot), 1)}


def _with_sources(snapshot: Snapshot, base: str, evidence_ids: list[str] | tuple[str, ...] | set[str]) -> str:
    mapping = _marker_of(snapshot)
    markers = sorted({mapping[eid] for eid in evidence_ids if eid in mapping}, key=lambda x: int(x[1:]))
    return base + ((" " + " ".join(f"[{m}]" for m in markers)) if markers else "")


def _chapter_blocks(view: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    grouped = {key: [] for key, _, _ in _FORMAL_CHAPTERS}
    for block in view["blocks"]:
        chapter = block.get("chapter") or _KIND_CHAPTER.get(block["kind"])
        if chapter in grouped and block["kind"] != "note":
            grouped[chapter].append(block)
    return grouped


def _split_paragraphs(text: str, limit: int = 250) -> list[str]:
    """只拆分段落，不删改正文；回读时去空白后仍须与冻结快照逐字一致。"""
    result: list[str] = []
    for raw in re.split(r"\n+", text):
        remaining = raw.strip()
        if not remaining:
            continue
        while len(remaining) > limit:
            cuts = [remaining.rfind(mark, 0, limit) for mark in ("。", "；", "\n")]
            cut = max(cuts)
            if cut < 100:
                cut = limit - 1
            result.append(remaining[: cut + 1].strip())
            remaining = remaining[cut + 1 :].strip()
        if remaining:
            result.append(remaining)
    return result


def _lead_sentence(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    match = re.search(r"[。！？]", text)
    lead = text[: match.end()] if match else text
    return lead if len(lead) <= 250 else ""


def _core_points(snapshot: Snapshot, grouped: dict[str, list[dict[str, Any]]]) -> list[str]:
    points: list[str] = []
    seen: set[str] = set()
    for chapter in ("conclusion", "company", "thesis", "financials"):
        for block in grouped[chapter]:
            if block["kind"] not in {"answer", "summary", "support", "chapter"}:
                continue
            lead = _lead_sentence(_to_s(block["text"]))
            if lead and lead not in seen:
                seen.add(lead)
                points.append(lead)
            if len(points) >= 5:
                return points
    for hypothesis in snapshot.hypotheses:
        text = _with_sources(snapshot, hypothesis.statement, hypothesis.support_evidence_ids)
        lead = _lead_sentence(text)
        if lead and lead not in seen:
            seen.add(lead)
            points.append(lead)
        if len(points) >= 5:
            break
    return points


def _forecast_value(snapshot: Snapshot, period: str, kind: str) -> tuple[str, str | None]:
    exact_keys = {
        "revenue": {"total_revenue_cny", "operating_revenue_cny", "revenue_cny"},
        "profit": {"net_profit_attributable_cny", "parent_net_profit_cny"},
        "eps": {"eps", "eps_cny", "eps_weighted", "eps_latest"},
        "pe": {"pe", "pe_ratio", "pe_ttm"},
    }[kind]
    labels = {
        "revenue": ("营业收入", "营收"),
        "profit": ("归母净利润", "归母净利"),
        "eps": ("每股收益", "EPS"),
        "pe": ("市盈率", "PE"),
    }[kind]
    year = period[:4]
    candidates = []
    for var in snapshot.variables:
        var_period = (var.period or "").upper()
        forecast_period = var_period.startswith(period) or (
            var_period.startswith(year) and var.value_type in {"forecast", "consensus", "assumption"}
        )
        if not forecast_period:
            continue
        key_match = var.variable_key in exact_keys
        label_match = any(label.casefold() in (var.label or "").casefold() for label in labels)
        if key_match or label_match:
            candidates.append(var)
    if not candidates:
        return "—", None
    var = max(candidates, key=lambda v: (v.variable_key in exact_keys, v.revision))
    value = var.value
    if kind in {"revenue", "profit"} and (var.unit or "元") in {"元", "CNY", "人民币元"}:
        value = value / Decimal(100000000)
    return fmt_number(value), var.source_evidence_id


def _forecast_rows(snapshot: Snapshot) -> tuple[list[list[str]], list[str]]:
    periods = ("2026E", "2027E", "2028E")
    specs = (("营业收入（亿元）", "revenue"), ("归母净利（亿元）", "profit"), ("EPS（元）", "eps"), ("PE（倍）", "pe"))
    rows: list[list[str]] = []
    evidence_ids: list[str] = []
    values: dict[str, list[str]] = {}
    for label, kind in specs:
        row = [label]
        values[kind] = []
        for period in periods:
            value, evidence_id = _forecast_value(snapshot, period, kind)
            row.append(value)
            values[kind].append(value)
            if evidence_id:
                evidence_ids.append(evidence_id)
        rows.append(row)
        if kind == "revenue" and any(value != "—" for value in values[kind]):
            yoy = ["同比（%）", "—"]
            for idx in range(1, len(periods)):
                try:
                    current = Decimal(values[kind][idx].replace(",", ""))
                    previous = Decimal(values[kind][idx - 1].replace(",", ""))
                    growth = (current / previous - 1) * 100 if previous else None
                except Exception:
                    growth = None
                yoy.append(fmt_number(growth) if growth is not None else "—")
            rows.append(yoy)
    return rows, evidence_ids


def _basic_value(snapshot: Snapshot, keys: set[str], labels: tuple[str, ...]) -> tuple[str, str | None]:
    variables = baseline(snapshot.variables)
    var = next((v for key, v in variables.items() if key in keys), None)
    if var is None:
        var = next((v for v in variables.values() if any(label in (v.label or "") for label in labels)), None)
    if var is None:
        return "—", None
    if var.unit in {"比例", "%"}:
        return fmt_number(var.value * 100, "%"), var.source_evidence_id
    if var.unit == "元" and any(term in var.variable_key for term in ("cap", "value", "amount")):
        return fmt_money_adaptive(var.value), var.source_evidence_id
    return fmt_number(var.value, var.unit), var.source_evidence_id


def _basic_rows(snapshot: Snapshot) -> tuple[list[list[str]], list[str]]:
    specs = [
        ("总股本", {"shares_total", "total_shares", "total_share_capital"}, ("总股本",)),
        ("总市值", {"market_cap_cny", "total_market_cap_cny"}, ("总市值",)),
        ("自由流通市值", {"free_float_cap_cny"}, ("自由流通市值",)),
        ("每股净资产", {"bvps", "bvps_cny"}, ("每股净资产", "BVPS")),
        ("52 周价格区间", {"price_52w_range"}, ("52 周",)),
        ("近 1 月日均成交额", {"avg_turnover_1m_cny"}, ("日均成交额",)),
        ("资产负债率", {"asset_liability_ratio"}, ("资产负债率",)),
        ("第一大股东持股比例", {"largest_shareholder_ratio"}, ("第一大股东",)),
    ]
    values: list[tuple[str, str]] = []
    evidence_ids: list[str] = []
    for label, keys, aliases in specs:
        value, evidence_id = _basic_value(snapshot, keys, aliases)
        values.append((label, value))
        if evidence_id:
            evidence_ids.append(evidence_id)
    if all(value == "—" for _, value in values):
        try:
            from .report_data import financial_periods
            periods = financial_periods(snapshot)
            for period, items in reversed(list(periods.items())):
                if {"total_assets", "total_liabilities"} <= items.keys() and items["total_assets"].value > 0:
                    ratio = items["total_liabilities"].value / items["total_assets"].value
                    values = [("资产负债率", fmt_number(ratio * 100, "%"))]
                    evidence_ids.extend([items["total_assets"].source_evidence_id,
                                         items["total_liabilities"].source_evidence_id])
                    break
        except Exception:
            pass
    values = [(label, value) for label, value in values if value != "—"]
    rows = []
    for idx in range(0, len(values), 2):
        left = values[idx]
        right = values[idx + 1] if idx + 1 < len(values) else ("", "")
        rows.append([left[0], left[1], right[0], right[1]])
    return rows, evidence_ids


def _field(paragraph: Any, instruction: str, placeholder: str = "") -> Any:
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = instruction
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = placeholder
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for element in (begin, instr, separate, text, end):
        run._r.append(element)
    return run


def _font(run: Any, size: float = 9, bold: bool = False, color: str = "666666") -> None:
    run.font.name = "Times New Roman"
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "宋体")


def _configure_section(section: Any) -> None:
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.2)
    section.left_margin = Cm(2.2)
    section.right_margin = Cm(2.2)


def _write_header_footer(section: Any, report_name: str, org: str) -> None:
    section.header.is_linked_to_previous = False
    section.footer.is_linked_to_previous = False
    header = section.header.paragraphs[0]
    header.text = ""
    header.paragraph_format.tab_stops.add_tab_stop(Cm(16.6), WD_TAB_ALIGNMENT.RIGHT)
    _font(header.add_run(f"{report_name}\t{org}"))
    ppr = header._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "4")
    bottom.set(qn("w:color"), "BFBFBF")
    borders.append(bottom)
    ppr.append(borders)

    footer = section.footer.paragraphs[0]
    footer.text = ""
    footer.paragraph_format.tab_stops.add_tab_stop(Cm(16.6), WD_TAB_ALIGNMENT.RIGHT)
    _font(footer.add_run("请务必阅读正文之后的信息披露和免责申明\t第 "))
    _font(_field(footer, "PAGE", "1"))
    _font(footer.add_run(" 页 共 "))
    _font(_field(footer, "NUMPAGES", "1"))
    _font(footer.add_run(" 页"))


def _clear_header_footer(section: Any) -> None:
    section.header.is_linked_to_previous = False
    section.footer.is_linked_to_previous = False
    section.header.paragraphs[0].text = ""
    section.footer.paragraphs[0].text = ""


def _set_headers(doc: Document, report_name: str, org: str) -> None:
    for section in doc.sections:
        _configure_section(section)
    _write_header_footer(doc.sections[0], report_name, org)
    doc.sections[0].different_first_page_header_footer = True
    doc.sections[0].first_page_header.paragraphs[0].text = ""
    doc.sections[0].first_page_footer.paragraphs[0].text = ""
    for section in list(doc.sections)[1:-1]:
        _clear_header_footer(section)
    _write_header_footer(doc.sections[-1], report_name, org)
    pg_num = OxmlElement("w:pgNumType")
    pg_num.set(qn("w:start"), "1")
    doc.sections[-1]._sectPr.append(pg_num)


def _format_document(doc: Document) -> None:
    """落实三线表、图表题和正文对齐；不改变任何数值或引文映射。"""
    for table in doc.tables:
        tbl_pr = table._tbl.tblPr
        old = tbl_pr.find(qn("w:tblBorders"))
        if old is not None:
            tbl_pr.remove(old)
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            element = OxmlElement(f"w:{edge}")
            if edge in {"top", "bottom"}:
                element.set(qn("w:val"), "single")
                element.set(qn("w:sz"), "12")
                element.set(qn("w:color"), "1A1A1A")
            else:
                element.set(qn("w:val"), "nil")
            borders.append(element)
        tbl_pr.insert_element_before(borders, "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription")
        for cell in table.rows[0].cells:
            tc_pr = cell._tc.get_or_add_tcPr()
            old_tc = tc_pr.find(qn("w:tcBorders"))
            if old_tc is not None:
                tc_pr.remove(old_tc)
            tc_borders = OxmlElement("w:tcBorders")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "6")
            bottom.set(qn("w:color"), "1A1A1A")
            tc_borders.append(bottom)
            tc_pr.insert_element_before(tc_borders, "w:shd", "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark")

    for paragraph in doc.paragraphs:
        text = paragraph.text.strip()
        if re.match(r"^[图表]\s*\d+\s", text):
            for run in paragraph.runs:
                run.bold = False
                run.font.size = Pt(9)
        indent = paragraph.paragraph_format.first_line_indent
        if text and indent is not None and indent.pt > 0:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        if text.startswith("原文："):
            for run in paragraph.runs:
                start = run.text.find("“")
                end = run.text.rfind("”")
                if start >= 0 and end > start:
                    quote = run.text[start + 1 : end]
                    if len(quote) > 120:
                        run.text = run.text[: start + 1] + quote[:120] + "……”" + run.text[end + 1 :]
                    break


def _add_cover(rb: Any, snapshot: Snapshot, grouped: dict[str, list[dict[str, Any]]], report_type: str) -> None:
    org = "机构信息未登记"
    rb._p("DRAFT｜内部审核稿", 12, True, "C00000", WD_ALIGN_PARAGRAPH.CENTER, after=6, cn="黑体")
    rb._p(org, 14, True, "1A1A1A", WD_ALIGN_PARAGRAPH.CENTER, after=12, cn="黑体")
    rb._p(report_type, 12, False, "666666", WD_ALIGN_PARAGRAPH.CENTER, after=8)
    rb._p(f"{snapshot.subject.name}（{snapshot.subject.market}:{snapshot.subject.ticker}）", 22, True, "1A1A1A", WD_ALIGN_PARAGRAPH.CENTER, after=8, cn="黑体")
    rb._p(snapshot.question or "公司基本面、驱动链与风险研究", 14, True, "1F5FA8", WD_ALIGN_PARAGRAPH.CENTER, after=5, cn="黑体")
    lead = _core_points(snapshot, grouped)
    subtitle = _lead_sentence(_to_s(grouped["conclusion"][0]["text"])) if grouped["conclusion"] else "基于已准入证据与已复算情景"
    rb._p(subtitle or "基于已准入证据与已复算情景", 11, False, "666666", WD_ALIGN_PARAGRAPH.CENTER, after=12)
    rb._p("机构、分析师、投资评级及行情字段未在快照中登记；本稿不得作为已签署对外研报。", 9, False, "666666", WD_ALIGN_PARAGRAPH.CENTER, after=10)

    cutoff = snapshot.as_of.strftime("%Y-%m-%d")
    rb.table(
        ["评级", "目标价区间（元）", "当前股价（元）", "报告日期", "数据截止日", "版本"],
        [["未评级", "—", "—", snapshot.created_at.strftime("%Y-%m-%d"), cutoff, snapshot.version_id]],
        "投资评级与版本指纹",
        "本报告快照登记；— 表示未登记，不代表数值为零",
        widths=[1.8, 3.0, 2.8, 2.8, 3.0, 3.2],
        font=8.5,
    )
    rb.table(
        ["分析师", "执业证书编号（SAC）", "分析区间", "研究状态", "报告性质"],
        [["未登记", "未登记", f"截至{cutoff}", snapshot.research_status, "DRAFT"]],
        "署名与研究口径",
        "本报告快照登记；签署信息缺失时保留 DRAFT 标识",
        widths=[2.6, 4.0, 3.6, 2.8, 3.6],
        font=9,
    )

    rb._p("核心观点", 12, True, "1A1A1A", before=8, after=4, cn="黑体")
    points = lead or ["当前快照未形成可对外发布的核心投资结论。"]
    for idx, point in enumerate(points[:7], 1):
        p = rb._p(f"{idx}. {point}", 10.5, after=3)
        p.paragraph_format.left_indent = Cm(0.5)
        p.paragraph_format.first_line_indent = Cm(-0.5)

    rb._p("风险提示", 12, True, "1A1A1A", before=8, after=4, cn="黑体")
    risks = [r.description for r in snapshot.risks[:5]]
    if not risks:
        risks = [b["text"] for b in grouped["risks"] if b["kind"] == "risk"][:5]
    if risks:
        for risk in risks:
            rb.bullet(_to_s(risk))
    else:
        rb.bullet("当前快照未登记完整风险项；正式交付前须完成风险核验。")

    forecast_rows, forecast_evidence = _forecast_rows(snapshot)
    forecast_available = any(cell != "—" for row in forecast_rows for cell in row[1:])
    if not forecast_available:
        forecast_rows = [[row[0], "未登记", "未登记", "未登记"] for row in forecast_rows]
    rb._p("盈利预测与估值摘要", 13, True, "1F5FA8", before=12, after=5, cn="黑体", style="Heading 1")
    rb.table(
        ["指标", "2026E", "2027E", "2028E"],
        forecast_rows,
        "盈利预测与估值摘要（2026E—2028E）",
        _with_sources(snapshot,
                      "当前快照未登记可比口径的年度预测变量；历史实际数据与研报论断不替代预测",
                      forecast_evidence),
        widths=[5.8, 3.6, 3.6, 3.6],
    )
    basic_rows, basic_evidence = _basic_rows(snapshot)
    rb.table(
        ["项目", "数值", "项目", "数值"],
        basic_rows,
        f"公司基本数据（截至{cutoff}）",
        _with_sources(snapshot, "公司披露及本报告快照；— 表示未登记", basic_evidence),
        widths=[4.0, 4.3, 4.0, 4.3],
    )


def _bookmark_paragraph(doc: Any, paragraph: Any, name: str) -> None:
    ids = [int(el.get(qn("w:id")) or 0) for el in doc.element.body.iter(qn("w:bookmarkStart"))]
    bid = max(ids, default=0) + 1
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(bid))
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(bid))
    # w:pPr must remain the first child of w:p. Word tolerates a bookmark
    # before it, while WPS may treat the resulting internal link as a file link.
    ppr = paragraph._p.pPr
    if ppr is None:
        paragraph._p.insert(0, start)
    else:
        paragraph._p.insert(list(paragraph._p).index(ppr) + 1, start)
    paragraph._p.append(end)


def _toc_link(paragraph: Any, text: str, anchor: str) -> None:
    link = OxmlElement("w:hyperlink")
    link.set(qn("w:anchor"), anchor)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "1F5FA8")
    props.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    props.append(underline)
    run.append(props)
    node = OxmlElement("w:t")
    node.text = text
    run.append(node)
    link.append(run)
    paragraph._p.append(link)


def _toc_page_ref(paragraph: Any, anchor: str) -> None:
    """Insert a live, clickable page number for an internal chapter bookmark."""
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = f" PAGEREF {anchor} \\h "
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    value = OxmlElement("w:t")
    value.text = "1"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.extend((begin, instruction, separate, value, end))
    _font(run, size=10, color="666666")


def _add_body(rb: Any, snapshot: Snapshot, view: dict[str, Any], grouped: dict[str, list[dict[str, Any]]], charts: list[dict[str, Any]]) -> None:
    chapter_numbers = {key: idx for idx, (key, _, _) in enumerate(_FORMAL_CHAPTERS, 1)}
    for key, title, subtitle in _FORMAL_CHAPTERS:
        heading = rb.h1(title)
        _bookmark_paragraph(rb.doc, heading, f"toc_{key}")
        rb.h2(f"{chapter_numbers[key]}.1 {subtitle}")
        if key == "financials":
            from .report_data import financial_periods, peer_table
            for period, row in financial_periods(snapshot).items():
                metrics = [row[k] for k in ("operating_revenue", "net_profit_attributable", "ocf") if k in row]
                if metrics:
                    text = "、".join(f"{v.label or v.variable_key}{v.value / 100000000:.2f}亿元" for v in metrics)
                    rb.body(_with_sources(snapshot, f"截至{period}，年初至期末合并口径的{text}。",
                                          [v.source_evidence_id for v in metrics]))
            peers = peer_table(snapshot)
            if peers:
                (market, year), rows, ids = peers
                rb.body(_with_sources(snapshot, f"以{market}总市值除以{year}财年归母净利润、营业收入计算静态PE、PS。毛利率按营业收入扣除营业成本后占收入的比例计算。", ids))
                rb.table(["可比公司", "代码", "PE（倍）", "PS（倍）", "毛利率"], rows,
                         "可比公司估值对比表", _with_sources(snapshot, "上传的同行市值和合并利润表", ids),
                         widths=[4, 3, 3, 3, 3], font=8.5)
        blocks = grouped[key]
        hypotheses = snapshot.hypotheses if key == "thesis" and not blocks else []
        if not blocks and not hypotheses:
            rb.body("当前快照未登记足够的已核验正文，本章不作超出数据的事实或估值判断。")
        for hypothesis in hypotheses:
            statement = _with_sources(snapshot, hypothesis.statement.rstrip("。"), hypothesis.support_evidence_ids)
            invalidation = "；".join(hypothesis.invalidation_conditions) or "未登记"
            next_check = hypothesis.next_check_event or "未登记"
            for text in _split_paragraphs(f"{statement}。失效条件：{invalidation}。下次核验：{next_check}。"):
                rb.body(text)
        for block in blocks:
            if block["kind"] == "answer" and key == "conclusion":
                continue  # 核心结论集中置于本章末尾，避免重复堆叠。
            for text in _split_paragraphs(_to_s(block["text"])):
                rb.body(text)
        if key == "conclusion":
            answers = [b for b in blocks if b["kind"] in {"answer", "summary"}]
            for block in answers:
                for text in _split_paragraphs(_to_s(block["text"])):
                    rb.body(text)
        if key == "financials" and not any(b["kind"] == "chapter" for b in blocks):
            rb.body("估值：当前快照未登记完整可比公司、盈利预测与行情记录，不形成可比估值或目标价结论。")
        for chart in [c for c in charts if c["chapter"] == title]:
            next_no = rb.fig_no + 1
            rb.body(f"如图 {next_no} 所示，图中仅呈现快照已登记数据及已复算情景。")
            source = _with_sources(snapshot, chart["source"], chart.get("evidence_ids") or [])
            rb.figure(chart["path"], chart["caption"], source)


def to_formal_docx(snapshot: Snapshot, out_path: str | Path) -> Path:
    """生成券商版式的 DRAFT 正式报告；内容完整性仍由 Skill 2.4 门禁独立判定。"""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    view = render_snapshot(snapshot)
    grouped = _chapter_blocks(view)
    rb = _builder_module().ReportBuilder(f"{snapshot.subject.name}公司深度报告")
    report_type = "首次覆盖报告" if snapshot.mode == "coverage" else "公司深度报告"
    _add_cover(rb, snapshot, grouped, report_type)

    rb.doc.add_section(WD_SECTION.NEW_PAGE)
    rb._p("目录", 15, True, "1F5FA8", WD_ALIGN_PARAGRAPH.CENTER, after=10, cn="黑体")
    # 保留隐藏的 Word TOC 域满足交付门禁。可见目录使用纯文本，避免
    # WPS 将内部书签误判为外部文件并弹出“无法打开指定的文件”。
    toc_field = rb.doc.add_paragraph()
    toc_run = _field(toc_field, 'TOC \\o "1-2" \\h \\z \\u')
    vanish = OxmlElement("w:vanish")
    toc_run._r.get_or_add_rPr().append(vanish)
    for key, title, subtitle in _FORMAL_CHAPTERS:
        entry = rb.doc.add_paragraph()
        entry.paragraph_format.left_indent = Cm(0.5)
        entry.paragraph_format.right_indent = Cm(0.5)
        entry.paragraph_format.space_after = Pt(12)
        entry_run = entry.add_run(f"{title}    {subtitle}")
        _font(entry_run, size=10, color="666666")
    update = OxmlElement("w:updateFields")
    update.set(qn("w:val"), "true")
    rb.doc.settings.element.append(update)
    rb.doc.add_section(WD_SECTION.NEW_PAGE)

    from .skill_charts import generate_charts

    charts = generate_charts(snapshot, path.parent / "figs")
    order = {title: i for i, (_, title, _) in enumerate(_FORMAL_CHAPTERS)}
    charts.sort(key=lambda c: order[c["chapter"]])
    _add_body(rb, snapshot, view, grouped, charts)
    rb.h1("来源索引")
    _, src_path = write_ledgers(snapshot, path.parent)
    used = sorted(
        {f"S{n}" for n in re.findall(r"\[S(\d+)\]", "\n".join(p.text for p in rb.doc.paragraphs))},
        key=lambda x: int(x[1:]),
    )
    if used:
        rb.bind_sources(str(src_path), only=tuple(used))
    else:
        rb.body("当前版本没有进入正式正文的已准入证据引用。")
    rb.disclosures(
        rating_standard="评级期限为未来 12 个月。买入：相对基准指数涨幅 ≥15%；增持：5%—15%；中性：−5%—5%；减持：≤−5%。当前报告未评级，不适用上述档位。",
        analyst_block="本报告分析师姓名及执业证书编号未登记，当前文稿为 DRAFT。正式签署前，签署分析师须确认其具备证券投资咨询执业资格，报告观点独立、客观，薪酬与具体推荐无关。",
        disclaimer=[
            "本报告信息来源于已登记的公开资料、用户上传材料或明确标识的演示材料，不代表本机构已对所有信息完成独立核验。",
            "本报告不构成任何证券买卖建议或收益承诺。投资者应独立判断并自行承担市场风险，不得将 DRAFT 文稿作为投资决策依据。",
            "未经机构授权，本报告不得复制、转载或向第三方分发。正式对外版本须完成机构署名、分析师签署及全部交付门禁。",
        ],
    )
    report_name = f"{snapshot.subject.name}（{snapshot.subject.market}:{snapshot.subject.ticker}）{report_type}"
    _format_document(rb.doc)
    _set_headers(rb.doc, report_name, "机构信息未登记")
    rb.save(str(path))

    problems = verify_formal_docx(path, snapshot, view, expected_figures=len(charts), charts=charts)
    if problems:
        try:
            path.unlink()
        except OSError:
            pass
        raise ExportCheckError("；".join(problems))
    return path


def verify_formal_docx(
    path: Path,
    snapshot: Snapshot,
    view: dict[str, Any] | None = None,
    expected_figures: int = 0,
    charts: list[dict[str, Any]] | None = None,
) -> list[str]:
    """回读正式 DOCX 的结构、冻结正文、S# 闭环、图表位置和版式域。"""
    view = view or render_snapshot(snapshot)
    doc = Document(str(path))
    paragraphs = [p.text for p in doc.paragraphs]
    table_text = [c.text for t in doc.tables for r in t.rows for c in r.cells]
    footer_text = [p.text for section in doc.sections for p in section.footer.paragraphs]
    all_text = "\n".join(paragraphs + table_text + footer_text)
    normalized = re.sub(r"\s+", "", all_text)
    problems: list[str] = []

    for required in (
        "DRAFT",
        snapshot.version_id,
        snapshot.subject.name,
        snapshot.as_of.strftime("%Y-%m-%d"),
        "核心观点",
        "风险提示",
        "盈利预测与估值摘要",
        "目录",
        "来源索引",
        "投资评级标准",
        "分析师声明",
        "免责声明",
        "请务必阅读正文之后的信息披露和免责申明",
    ):
        if required not in all_text:
            problems.append(f"正式报告回读缺少必需内容：{required}")
    for forbidden in ("研究工作底稿", "非正式交付文件", "段落索引（段落", "缺口、审查与变化说明"):
        if forbidden in all_text:
            problems.append(f"正式报告混入工作底稿内容：{forbidden}")
    if re.search(r"\[E\d+\]", all_text):
        problems.append("正式报告仍含工作底稿 E# 角标")

    grouped = _chapter_blocks(view)
    for blocks in grouped.values():
        for block in blocks:
            for issue in block["issues"]:
                if issue.startswith("unresolved"):
                    problems.append(f"正式正文存在未解析引用：{issue}")
            block_norm = re.sub(r"\s+", "", _to_s(block["text"]))
            if block_norm and block_norm not in normalized:
                problems.append("正式报告正文回读与冻结快照不一致")

    xml = doc.element.xml
    if 'TOC \\o "1-2" \\h \\z \\u' not in xml:
        problems.append("正式报告缺少 Word TOC 域")
    footer_xml = "".join(section.footer._element.xml for section in doc.sections)
    if "PAGE" not in footer_xml or "NUMPAGES" not in footer_xml:
        problems.append("正式报告页脚缺少 PAGE/NUMPAGES 域")
    for section in doc.sections:
        if abs(section.page_width.cm - 21.0) > 0.05 or abs(section.page_height.cm - 29.7) > 0.05:
            problems.append("正式报告页面不是 A4")
            break
        if any(abs(x.cm - 2.2) > 0.05 for x in (section.top_margin, section.bottom_margin, section.left_margin, section.right_margin)):
            problems.append("正式报告页边距不符合 2.2cm 规范")
            break

    if "来源索引" in paragraphs:
        idx = paragraphs.index("来源索引")
        body = "\n".join(paragraphs[:idx] + table_text)
        index = "\n".join(paragraphs[idx + 1 :])
        body_ids = set(re.findall(r"\[S(\d+)\]", body))
        index_ids = set(re.findall(r"\[S(\d+)\]", index))
        if body_ids != index_ids:
            problems.append(f"正式报告 S# 正文与来源索引不闭环：正文{sorted(body_ids)}，索引{sorted(index_ids)}")
        bookmarks = {el.get(qn("w:name")) for el in doc.element.body.iter(qn("w:bookmarkStart"))}
        anchors = {el.get(qn("w:anchor")) for el in doc.element.body.iter(qn("w:hyperlink"))}
        for number in body_ids:
            if f"src_S{number}" not in bookmarks or f"src_S{number}" not in anchors:
                problems.append(f"正式报告 S{number} 缺少可点击溯源链接或书签")

    if len(doc.inline_shapes) != expected_figures:
        problems.append(f"正式报告图表回读不一致：应有 {expected_figures} 张，实际 {len(doc.inline_shapes)} 张")
    caption_nos = [int(m.group(1)) for p in paragraphs if (m := re.match(r"^图\s*(\d+)\s", p))]
    if caption_nos != list(range(1, expected_figures + 1)):
        problems.append("正式报告图题未按 1..N 连续编号")
    for idx, text in enumerate(paragraphs):
        if re.match(r"^图\s*\d+\s", text):
            nxt = paragraphs[idx + 1] if idx + 1 < len(paragraphs) else ""
            if not nxt.startswith("资料来源："):
                problems.append(f"正式报告图题后缺资料来源行：{text[:24]}")
    table_caps = [p for p in paragraphs if re.match(r"^表\s*\d+\s", p)]
    if len(table_caps) != len(doc.tables):
        problems.append(f"正式报告表格数与表题数不一致：{len(doc.tables)} / {len(table_caps)}")

    if charts is not None:
        expected_by_no = {idx: chart["chapter"] for idx, chart in enumerate(charts, 1)}
        current = ""
        for text in paragraphs:
            if text in {title for _, title, _ in _FORMAL_CHAPTERS}:
                current = text
            match = re.match(r"^图\s*(\d+)\s", text)
            if match and current != expected_by_no.get(int(match.group(1))):
                problems.append(f"正式报告图 {match.group(1)} 未嵌入所属章节")
    return problems
