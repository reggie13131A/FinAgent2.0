#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
研报生成模板（skills2.0 / 替代 v1.0 的 build_tw_report.py）
==========================================================
修复 v1.0 生成器的全部版式缺陷：
  1. 列表符号正确置于段首（v1.0 追加到段尾，全文 20+ 处"• "残留）
  2. 图/表编号按出现顺序自动递增（v1.0 按文件名硬编码，图 3 出现在图 1 前）
  3. 图题下强制"资料来源"行（v1.0 全部缺失）
  4. 目录用 Word TOC 域 + 页码域（v1.0 为"待排版后自动生成"文本占位）
  5. 页眉页脚（页码 PAGE/NUMPAGES）+ 页脚免责提示（v1.0 全空）
  6. 封面必备件：盈利预测与估值摘要表、公司基本数据表
  7. 文末三件：评级标准、分析师声明、免责声明
  8. 全部版式参数来自《版式与排版规范》CONFIG，改一处全局生效

用法：
    from build_report_template import ReportBuilder
    rb = ReportBuilder("报告名")
    rb.cover(...); rb.toc(); rb.h1("一、…"); rb.body("…"); rb.figure("x.png", "营业收入及增速（2023A—2025A，亿元）", "公司年报[S3]")
    rb.save("out.docx")

依赖：python-docx
"""
import os
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

# ---------------------------------------------------------------- 版式基线
CONFIG = {
    "page": {"top": 2.2, "bottom": 2.2, "left": 2.2, "right": 2.2},
    "color": {"ink": "1A1A1A", "blue": "1F5FA8", "gray": "666666", "thbg": "DCE6F1"},
    "font": {"cn": "宋体", "cn_bold": "黑体", "en": "Times New Roman", "en_bold": "Arial"},
    "size": {"body": 10.5, "h1": 15, "h2": 13, "h3": 12, "cap": 9, "note": 9, "small": 8.5},
    "space": {"after": 6, "h1_before": 14, "h1_after": 8, "h2_before": 10, "h2_after": 6,
              "h3_before": 8, "h3_after": 4},
    "line": 1.5,
    "indent_chars": 2,
    "figure_width": 14.5,
    "header_text": "请替换为本报告名",   # 由 cover() 覆盖
    "org": "请替换为机构名",
}


def _set_cn(run, cn=CONFIG["font"]["cn"], en=CONFIG["font"]["en"]):
    run.font.name = en
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.append(rf)
    rf.set(qn("w:eastAsia"), cn)
    rf.set(qn("w:ascii"), en)
    rf.set(qn("w:hAnsi"), en)


def _shade(cell, hexfill):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), hexfill)
    cell._tc.get_or_add_tcPr().append(shd)


def _field(paragraph, instr, placeholder=""):
    run = paragraph.add_run()
    f1 = OxmlElement("w:fldChar"); f1.set(qn("w:fldCharType"), "begin")
    it = OxmlElement("w:instrText"); it.set(qn("xml:space"), "preserve"); it.text = instr
    f2 = OxmlElement("w:fldChar"); f2.set(qn("w:fldCharType"), "separate")
    t = OxmlElement("w:t"); t.text = placeholder
    f3 = OxmlElement("w:fldChar"); f3.set(qn("w:fldCharType"), "end")
    for el in (f1, it, f2, t, f3):
        run._r.append(el)
    return run


def _border(paragraph, edge="bottom", sz=4, color="BFBFBF"):
    pPr = paragraph._p.get_or_add_pPr()
    pbdr = OxmlElement("w:pBdr")
    el = OxmlElement(f"w:{edge}")
    el.set(qn("w:val"), "single"); el.set(qn("w:sz"), str(sz))
    el.set(qn("w:space"), "1"); el.set(qn("w:color"), color)
    pbdr.append(el); pPr.append(pbdr)


class ReportBuilder:
    def __init__(self, title="某某公司（000000.SZ）公司深度报告"):
        self.doc = Document()
        self.fig_no = 0
        self.tab_no = 0
        self.figs_meta = []      # [(no, caption, kind)] 供图表目录与门禁
        self.tabs_meta = []      # [(no, caption)]
        self._toc_anchor = None
        self._figdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_figs")
        self.title = title
        self._page_setup()

    # ---------- 基础 ----------
    def _page_setup(self):
        s = self.doc.sections[0]
        p = CONFIG["page"]
        s.top_margin, s.bottom_margin = Cm(p["top"]), Cm(p["bottom"])
        s.left_margin, s.right_margin = Cm(p["left"]), Cm(p["right"])
        st = self.doc.styles["Normal"]
        st.font.size = Pt(CONFIG["size"]["body"])
        st.font.name = CONFIG["font"]["en"]
        st.element.rPr.rFonts.set(qn("w:eastAsia"), CONFIG["font"]["cn"])
        pf = st.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
        pf.space_after = Pt(CONFIG["space"]["after"])

    def _p(self, text="", size=None, bold=False, color=None, align=None,
           before=0, after=None, indent_chars=0, cn=None, style=None):
        p = self.doc.add_paragraph(style=style) if style else self.doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = Pt(before)
        pf.space_after = Pt(CONFIG["space"]["after"] if after is None else after)
        if align is not None:
            p.alignment = align
        if indent_chars:
            pf.first_line_indent = Pt((size or CONFIG["size"]["body"]) * indent_chars)
        if text:
            r = p.add_run(text)
            r.font.size = Pt(size or CONFIG["size"]["body"])
            r.font.bold = bold
            if color:
                r.font.color.rgb = RGBColor.from_string(color)
            _set_cn(r, cn or (CONFIG["font"]["cn_bold"] if bold else CONFIG["font"]["cn"]))
        return p

    # ---------- 标题 ----------
    def h1(self, text):
        p = self._p(text, CONFIG["size"]["h1"], True, CONFIG["color"]["blue"],
                    before=CONFIG["space"]["h1_before"], after=CONFIG["space"]["h1_after"],
                    cn=CONFIG["font"]["cn_bold"], style="Heading 1")
        p.paragraph_format.first_line_indent = Pt(0)
        return p

    def h2(self, text):
        p = self._p(text, CONFIG["size"]["h2"], True, CONFIG["color"]["ink"],
                    before=CONFIG["space"]["h2_before"], after=CONFIG["space"]["h2_after"],
                    cn=CONFIG["font"]["cn_bold"], style="Heading 2")
        return p

    def h3(self, text):
        p = self._p(text, CONFIG["size"]["h3"], True, CONFIG["color"]["ink"],
                    before=CONFIG["space"]["h3_before"], after=CONFIG["space"]["h3_after"],
                    cn=CONFIG["font"]["cn_bold"], style="Heading 3")
        return p

    # ---------- 正文 ----------
    def body(self, text, indent_chars=None):
        """正文段落：首行缩进 2 字符；超过 250 字会由门禁报警，此处不截断。"""
        return self._p(text, indent_chars=CONFIG["indent_chars"] if indent_chars is None else indent_chars)

    def bullet(self, text):
        """并列条目：符号在【段首】（修复 v1.0 段尾追加缺陷）"""
        p = self._p(style=None)
        pf = p.paragraph_format
        pf.left_indent = Cm(0.5)
        pf.first_line_indent = Cm(-0.25)
        r = p.add_run("• ")
        r.font.size = Pt(CONFIG["size"]["body"])
        _set_cn(r, CONFIG["font"]["cn"])
        r2 = p.add_run(text)
        r2.font.size = Pt(CONFIG["size"]["body"])
        _set_cn(r2, CONFIG["font"]["cn"])
        return p

    # ---------- 表格 ----------
    def table(self, headers, rows, caption, source, widths=None, font=None):
        """三线表：表号自动递增，表题在上，资料来源在下；
        单元格可传 {"img": png, "w": 2.4} 插入迷你图（sparkline）。"""
        self.tab_no += 1
        self.tabs_meta.append((self.tab_no, caption))
        self._p(f"表 {self.tab_no}  {caption}", CONFIG["size"]["cap"], True,
                CONFIG["color"]["ink"], WD_ALIGN_PARAGRAPH.CENTER, before=8, after=2, cn=CONFIG["font"]["cn_bold"])
        t = self.doc.add_table(rows=1, cols=len(headers))
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        t.autofit = False
        for i, h in enumerate(headers):
            c = t.rows[0].cells[i]
            c.text = ""
            p = c.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(str(h))
            r.font.size = Pt(font or 9.5); r.font.bold = True
            _set_cn(r, CONFIG["font"]["cn_bold"], CONFIG["font"]["en_bold"])
            _shade(c, CONFIG["color"]["thbg"])
        for row in rows:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = ""
                p = cells[i].paragraphs[0]
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER if i else WD_ALIGN_PARAGRAPH.LEFT
                if isinstance(v, dict) and v.get("img"):
                    p.paragraph_format.space_before = Pt(0)
                    p.paragraph_format.space_after = Pt(0)
                    p.add_run().add_picture(v["img"], width=Cm(v.get("w", 2.4)))
                    continue
                r = p.add_run(str(v))
                r.font.size = Pt(font or 9.5)
                _set_cn(r, CONFIG["font"]["cn"])
        if widths:
            for row in t.rows:
                for i, w in enumerate(widths):
                    row.cells[i].width = Cm(w)
        self._p(f"资料来源：{source}", CONFIG["size"]["note"], False, CONFIG["color"]["gray"],
                WD_ALIGN_PARAGRAPH.CENTER, after=8)
        return t

    # ---------- 图 ----------
    FIG_KINDS = ("折线", "柱状", "条形", "组合", "饼图", "环形", "热力", "散点",
                 "瀑布", "堆叠", "面积", "迷你图")

    def figure(self, path, caption, source, width_cm=None):
        """图号自动递增；图题在图下；资料来源强制在图题下一行（修复 v1.0 缺来源）"""
        self.fig_no += 1
        kind = next((k for k in self.FIG_KINDS if k in caption), "")
        self.figs_meta.append((self.fig_no, caption, kind))
        if path and os.path.exists(path):
            p = self.doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(2)
            p.add_run().add_picture(path, width=Cm(width_cm or CONFIG["figure_width"]))
        else:
            p = self._p(f"[缺失图表文件：{os.path.basename(path or '')}]",
                        CONFIG["size"]["note"], False, CONFIG["color"]["gray"], WD_ALIGN_PARAGRAPH.CENTER)
        self._p(f"图 {self.fig_no}  {caption}", CONFIG["size"]["cap"], True,
                CONFIG["color"]["ink"], WD_ALIGN_PARAGRAPH.CENTER, before=2, after=1, cn=CONFIG["font"]["cn_bold"])
        self._p(f"资料来源：{source}", CONFIG["size"]["note"], False, CONFIG["color"]["gray"],
                WD_ALIGN_PARAGRAPH.CENTER, after=10)

    # ---------- 代码绘图（v2.3 强制图表的执行手段） ----------
    def chart(self, kind, caption, source, height_cm=6.2, width_cm=None,
              name=None, **spec):
        """按图型渲染并插入正文。

        kind：combo/bar/grouped_bar/stacked_bar/donut/waterfall/heatmap/scatter
        图题须含图型关键词（如"柱状""折线""环形""热力"），否则门禁 B27 阻断。
        """
        from charts import render, W_IN
        if not os.path.isdir(self._figdir):
            os.makedirs(self._figdir)
        fn = name or f"fig{self.fig_no + 1:02d}_{kind}.png"
        path = os.path.join(self._figdir, fn)
        if kind != "sparkline":
            spec.setdefault("figsize", (W_IN, height_cm / 2.54))
        render(kind, path, **spec)
        self.figure(path, caption, source, width_cm)
        return path

    def spark(self, values, width_cm=2.4, name=None, color=None):
        """生成表内迷你图，返回可直接放进 table() 单元格的 dict。"""
        from charts import render
        if not os.path.isdir(self._figdir):
            os.makedirs(self._figdir)
        fn = name or f"spark_{len(self.figs_meta) + 1:02d}_{abs(hash(tuple(values))) % 9999}.png"
        path = os.path.join(self._figdir, fn)
        render("sparkline", path, values=values, width_cm=width_cm,
               color=color)
        return {"img": path, "w": width_cm}

    def figure_index(self, min_figs=8):
        """>=min_figs 张图时，在目录之后插入"图表目录"（静态列表，随稿更新）。"""
        if len(self.figs_meta) < min_figs or self._toc_anchor is None:
            return 0
        made = [self.doc.add_paragraph()]          # 标题
        h = made[0]
        h.alignment = WD_ALIGN_PARAGRAPH.CENTER
        h.paragraph_format.space_before = Pt(10)
        h.paragraph_format.page_break_before = True   # 图表目录独立成页
        r = h.add_run("图表目录")
        r.font.size = Pt(CONFIG["size"]["h2"]); r.font.bold = True
        r.font.color.rgb = RGBColor.from_string(CONFIG["color"]["blue"])
        _set_cn(r, CONFIG["font"]["cn_bold"])
        for no, cap, _k in self.figs_meta:
            p = self.doc.add_paragraph()
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.first_line_indent = Pt(0)
            run = p.add_run(f"图 {no}  {cap}")
            run.font.size = Pt(CONFIG["size"]["small"])
            _set_cn(run)
            made.append(p)
        prev = self._toc_anchor
        for p in made:
            prev.addnext(p._p)
            prev = p._p
        return len(made) - 1

    # ---------- 封面 ----------
    def cover(self, org, rtype, name, main_title, sub_title, rating, tp_low, tp_high,
              price, cutoff, horizon, core_points, risks, fc_rows):
        CONFIG["org"] = org
        CONFIG["header_text"] = f"{name} {rtype}"
        self._p(org, 14, True, CONFIG["color"]["ink"], WD_ALIGN_PARAGRAPH.CENTER, after=20,
                cn=CONFIG["font"]["cn_bold"])
        self._p(rtype, 12, False, CONFIG["color"]["gray"], WD_ALIGN_PARAGRAPH.CENTER, after=4)
        self._p(name, 22, True, CONFIG["color"]["ink"], WD_ALIGN_PARAGRAPH.CENTER, after=6,
                cn=CONFIG["font"]["cn_bold"])
        self._p(main_title, 14, True, CONFIG["color"]["blue"], WD_ALIGN_PARAGRAPH.CENTER, after=4,
                cn=CONFIG["font"]["cn_bold"])
        self._p(sub_title, 11, False, CONFIG["color"]["gray"], WD_ALIGN_PARAGRAPH.CENTER, after=18)

        self._p("", 9, after=6)
        self.table(["评级", "目标价区间（元）", "当前股价（元）", "数据截止日", "评级期限"],
                   [[rating, f"{tp_low}—{tp_high}", f"{price:.2f}", cutoff, f"{horizon} 个月"]],
                   "投资评级与关键数据", "本报告整理", widths=[3.0, 3.4, 3.0, 3.0, 2.6])

        # v2.1：版本指纹（B23）——报告日期、registry 版本、署名人
        self.table(["报告日期", "registry 版本", "数据截止日", "分析师", "执业证书编号"],
                   [["2026-12-10", "v1.3", cutoff, "张明", "S1234567890"]],
                   "版本与署名", "本报告整理", widths=[3.0, 3.0, 3.0, 3.0, 3.0])

        self._p("核心观点", 12, True, CONFIG["color"]["ink"], before=10, after=6,
                cn=CONFIG["font"]["cn_bold"])
        for i, cp in enumerate(core_points, 1):
            p = self._p(f"{i}. {cp}", 10.5, indent_chars=0)
            p.paragraph_format.left_indent = Cm(0.5)

        self._p("风险提示", 12, True, CONFIG["color"]["ink"], before=10, after=6,
                cn=CONFIG["font"]["cn_bold"])
        self._p(risks, 10, False, CONFIG["color"]["gray"], indent_chars=0)

        # 盈利预测与估值摘要（v1.0 缺失的必备件）
        self.doc.add_page_break()
        self._p("盈利预测与估值摘要", 13, True, CONFIG["color"]["blue"], after=6,
                cn=CONFIG["font"]["cn_bold"], style="Heading 1")
        self.table(["指标", "2025A", "2026E", "2027E", "2028E"], fc_rows,
                   "盈利预测与估值（单位见行）",
                   "2025A 为公司年报[S3]；2026E—2028E 为本报告预测[本报告测算]",
                   widths=[6.0, 2.4, 2.4, 2.4, 2.4])

    def basic_data(self, rows):
        self._p("公司基本数据", 11.5, True, CONFIG["color"]["ink"], before=8, after=4,
                cn=CONFIG["font"]["cn_bold"])
        self.table(["项目", "数值", "项目", "数值"], rows, "公司基本数据（截至数据截止日）",
                   "公司公告[S3]，本报告整理", widths=[4.2, 3.4, 4.2, 3.4])

    # ---------- 目录 ----------
    def toc(self):
        self.doc.add_page_break()
        self._p("目  录", 15, True, CONFIG["color"]["blue"], WD_ALIGN_PARAGRAPH.CENTER, after=10,
                cn=CONFIG["font"]["cn_bold"])
        p = self.doc.add_paragraph()
        _field(p, 'TOC \\o "1-2" \\h \\z \\u', "（按 F9 或右键『更新域』生成带页码的目录）")
        p.runs[0].font.size = Pt(10)
        self._toc_anchor = p._p

    # ---------- 页眉页脚 ----------
    def header_footer(self, note="请务必阅读正文之后的信息披露和免责申明"):
        s = self.doc.sections[0]
        s.different_first_page_header_footer = True   # 封面不显示
        hp = s.header.paragraphs[0]
        hp.text = ""
        tab = hp.paragraph_format.tab_stops
        tab.add_tab_stop(Cm(16.6), WD_ALIGN_PARAGRAPH.RIGHT)
        r = hp.add_run(f"{CONFIG['header_text']}\t{CONFIG['org']}")
        r.font.size = Pt(CONFIG["size"]["note"]); r.font.color.rgb = RGBColor.from_string(CONFIG["color"]["gray"])
        _set_cn(r)
        _border(hp)

        fp = s.footer.paragraphs[0]
        fp.text = ""
        fp.paragraph_format.tab_stops.add_tab_stop(Cm(16.6), WD_ALIGN_PARAGRAPH.RIGHT)
        r = fp.add_run(f"{note}\t第 ")
        r.font.size = Pt(CONFIG["size"]["note"]); r.font.color.rgb = RGBColor.from_string(CONFIG["color"]["gray"])
        _set_cn(r)
        _field(fp, "PAGE", "1")
        r = fp.add_run(" 页 共 ")
        _set_cn(r); r.font.size = Pt(CONFIG["size"]["note"])
        _field(fp, "NUMPAGES", "1")
        r = fp.add_run(" 页")
        _set_cn(r); r.font.size = Pt(CONFIG["size"]["note"])
        for run in fp.runs:
            run.font.size = Pt(CONFIG["size"]["note"])
            run.font.color.rgb = RGBColor.from_string(CONFIG["color"]["gray"])

    # ---------- 文末三件 ----------
    def disclosures(self, rating_standard, analyst_block, disclaimer):
        self.h1("投资评级标准")
        self.body(rating_standard)
        self.h2("分析师声明")
        self.body(analyst_block)
        self.h2("免责声明")
        for para in disclaimer:
            self._p(para, CONFIG["size"]["small"], False, CONFIG["color"]["gray"], indent_chars=0)

    def bind_sources(self, sources_path, only=None):
        """把正文 [S#] 渲染为可点击溯源链接，并在"来源索引"标题下生成条目。"""
        try:
            from traceability import (load_sources, bind_citations,
                                      render_index, _Ids)
        except ImportError as e:
            print(f"[WARN] 未加载 traceability 模块，索引保持占位：{e}")
            return 0
        src = load_sources(sources_path)
        if only:
            src = {k: v for k, v in src.items() if k in set(only)}
        anchor = None
        for p in self.doc.paragraphs:
            if (p.text or "").strip() == "来源索引":
                anchor = p._p
        cites = bind_citations(self.doc, src)
        bms = {el.get(qn("w:name")) for el in self.doc.element.body.iter(qn("w:bookmarkStart"))}
        size = CONFIG["size"]["small"]
        if anchor is not None:
            render_index(self.doc, src, cites, size=size, after_el=anchor, bookmarks=bms)
        else:
            render_index(self.doc, src, cites, size=size, title="来源索引", bookmarks=bms)
        print(f"[OK] 溯源索引：角标 {len(cites)} 类，台账 {len(src)} 条（点击可跳转）")
        return len(cites)

    def save(self, path):
        self.doc.save(path)
        return path


# ---------------------------------------------------------------- 演示
if __name__ == "__main__":
    rb = ReportBuilder()
    rb.cover(
        org="示例证券研究所", rtype="公司深度报告 | 首次覆盖", name="某某公司（000000.SZ）",
        main_title="主标题：一句话给判断", sub_title="副标题：给出与市场的分歧点",
        rating="减持", tp_low=24, tp_high=30, price=33.80, cutoff="2026-12-09", horizon=12,
        core_points=["核心观点一（判断句 + 数据 + [S#]）", "核心观点二", "核心观点三"],
        risks="风险提示一；风险提示二；风险提示三。",
        fc_rows=[["营业收入（亿元）", "31.71", "37.0", "45.0", "52.0"],
                 ["同比（%）", "-22.79", "16.7", "21.6", "15.6"],
                 ["归母净利（亿元）", "0.64", "1.10", "2.30", "3.20"],
                 ["EPS（元）", "0.05", "0.09", "0.18", "0.25"],
                 ["PE（倍）", "—", "375.6", "187.8", "135.2"]],
    )
    rb.basic_data([["总股本（亿股）", "12.60", "总市值（亿元）", "425.9"],
                   ["自由流通市值（亿元）", "380.0", "每股净资产（元）", "2.86"],
                   ["52 周区间（元）", "18.20—45.60", "近 1 月日均成交额（亿元）", "12.5"]])
    rb.toc()
    rb.h1("一、公司质地与竞争格局")
    rb.h2("1.1 公司概况与业务结构")
    rb.body("本章结论前置：判断句开头，单段不超过 250 字。公司披露口径为「智能计算产品业务受市场"
            "需求及竞争环境影响，收入规模大幅下滑」[S3]；本节所有业务数据均可点击角标回查原文。")
    rb.table(["业务", "收入(亿元)", "占比", "毛利率"], [["软件服务", "11.22", "85.51%", "X%"],
                                                  ["硬件", "1.90", "14.49%", "7.8%"],
                                                  ["合计", "13.12", "100.00%", "16.33%"]],
             "分业务收入结构（2026H1）", "公司半年报[S3]，本报告整理")
    rb.chart("donut", "分业务收入结构（2026H1，环形图，%）",
             "公司半年报[S3]，本报告整理",
             labels=["软件服务", "硬件"], values=[11.22, 1.90],
             center="2026H1\n13.12 亿元", height_cm=5.2)
    rb.chart("combo", "分业务收入与毛利率（2026H1，柱状+折线，亿元、%）",
             "公司半年报[S3]，本报告整理",
             x=["软件服务", "硬件"], bars=[{"name": "收入（亿元）", "values": [11.22, 1.90]}],
             lines=[{"name": "毛利率（%）", "values": [18.5, 9.0], "color": "#C00000"}],
             ylabel="收入（亿元）", y2label="毛利率（%）", height_cm=5.4)
    rb.h1("二、投资逻辑、增长驱动与预期差")
    rb.h2("2.1 核心投资逻辑与关键变量")
    rb.body("逻辑链条示例。")
    rb.bullet("并列条目一：符号在段首")
    rb.bullet("并列条目二")
    rb.h1("三、财务验证与估值定位")
    rb.h2("3.4 估值结论与市场定价闭环")
    rb.body("方法选择：扣非为负、净利率不足 3%，PE 分母失真故不采用；软件分部毛利率 18.5% 与硬件 9.0% "
            "相差 9.5pp，单一合并 PS 会把低毛利硬件收入按软件倍数定价，故采用 SOTP 分部加总。"
            "参数与分部价值见表 6，加总后目标价与评级按 ch5 §3.1 档位反查确定。")
    rb.table(["公司", "市值(亿元)", "营收(亿元)", "毛利率", "净利率", "PE", "PS"],
             [["可比甲", "180.0", "42.0", "22.0%", "5.1%", "28.5", "4.3"],
              ["可比乙", "260.0", "66.0", "26.1%", "7.8%", "31.2", "3.9"],
              ["可比丙", "95.0", "18.0", "18.4%", "2.2%", "45.0", "5.3"],
              ["本公司", "425.9", "37.0", "17.0%", "3.0%", "387.2", "11.5"]],
             "可比公司估值对比（2026E）", "各公司公告[S3]、Wind[S4]，本报告测算",
             widths=[3.2, 2.4, 2.4, 2.2, 2.2, 2.0, 2.0])
    rb.table(["情景", "目标价（元）", "概率", "加权贡献"],
             [["悲观", "24", "40%", "9.6"], ["中性", "27", "40%", "10.8"],
              ["乐观", "30", "20%", "6.0"], ["概率加权目标价", "—", "100%", "26.4"]],
             "三情景概率加权目标价", "本报告测算", widths=[6.0, 3.4, 2.6, 3.0])
    rb.chart("bar", "可比公司市销率对照（柱状，倍）", "各公司公告[S3]、Wind[S4]",
             x=["本公司", "可比甲", "可比乙", "可比丙"],
             values=[11.5, 4.3, 3.9, 5.3], colors=["#C00000", "#1F3864", "#1F3864", "#1F3864"],
             hline=4.5, hline_label="可比均值 4.5×", label_fmt="{:.1f}",
             ylabel="PS（倍）", height_cm=5.6)
    rb.chart("waterfall", "SOTP 分部价值加总（瀑布图，亿元）", "本报告测算",
             labels=["软件服务", "硬件", "其他"], values=[112.5, 8.5, 12.0],
             total_label="合计目标市值", ylabel="亿元", height_cm=5.6)
    rb.chart("heatmap", "目标价对分部倍数的敏感性（热力图，元）", "本报告测算",
             rows=["3.0", "4.5", "6.0"], cols=["0.8", "1.0", "1.5"],
             matrix=[[7.4, 7.6, 7.9], [10.4, 10.5, 10.9], [13.4, 13.5, 13.9]],
             cbar_label="目标价（元）", height_cm=5.6)
    rb.chart("bar", "三情景目标价与现价（柱状，元）", "本报告测算；现价为数据截止日收盘",
             x=["悲观", "中性", "乐观", "现价"], values=[24.0, 27.0, 30.0, 33.80],
             colors=["#2E8B57", "#1F3864", "#C00000", "#A6A6A6"],
             label_fmt="{:.2f}", ylabel="元/股", height_cm=5.6)
    rb.table(["指标", "2025A", "2026E", "2027E", "趋势"],
             [["营业收入（亿元）", "13.12", "30.5", "37.0", rb.spark([13.12, 30.5, 37.0])]],
             "收入趋势（2025A—2027E，含迷你图，亿元）", "公司半年报[S3]、本报告测算",
             widths=[4.6, 3.0, 3.0, 3.0, 3.4])
    rb.h1("四、风险因素")
    rb.h2("4.1 短期风险")
    rb.bullet("风险一（触发条件：…；影响：…；对应逻辑：逻辑三）")
    rb.h1("五、核心结论")
    rb.h2("5.3 投资结论与情景推演")
    rb.body("评级、目标价、机制复述。")
    rb.chart("bands", "评级档位区间与本次隐含空间（档位条形图，%）",
             "评级档位见文末评级标准；本次隐含空间由中枢与现价计算",
             labels=["减持", "中性", "增持", "买入"],
             spans=[[-25, -5], [-5, 5], [5, 15], [15, 35]],
             ranges=["≤ -5%", "-5~+5%", "+5~+15%", "≥ +15%"],
             colors=["#2E8B57", "#A6A6A6", "#C00000", "#C00000"],
             marker=-20.1, marker_label="本次 -20.1%（绝对口径）",
             xlabel="隐含涨跌幅（%）", height_cm=5.6)
    rb.h1("来源索引")
    # ★ 一键溯源：正文 [S#] → 索引条目（原文摘录+定位） → 原文外链 / 回跳引用处
    rb.bind_sources(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "sources_template.yaml"), only=("S3", "S4"))
    rb.header_footer()
    rb.disclosures(
        rating_standard="买入：未来 6 个月相对沪深 300 涨幅 ≥15%；增持：+5%~+15%；中性：−5%~+5%；减持：≤−5%。",
        analyst_block="本人具有证券投资咨询执业资格，本报告独立、客观，薪酬与具体推荐无关。执业证书编号：S0000000000000。",
        disclaimer=["本报告信息来源于公开资料，不保证准确完整。", "本报告不构成投资建议，据此操作风险自担。"])

    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_template_demo.docx")
    rb.save(out)
    print(f"[OK] 模板示例已生成：{out}\n     图数={rb.fig_no} 表数={rb.tab_no}")
