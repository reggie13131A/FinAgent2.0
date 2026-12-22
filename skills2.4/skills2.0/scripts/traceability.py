#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键溯源模块（skills2.0 v2.2 / 新增）
=====================================
把报告里的 [S#] 角标从「纯文本」升级为「可点击的书签超链接」，形成闭环：

    正文 [S3]  ──点击──▶  文末来源索引 S3 条目
                            ├─ 原文摘录（quote，逐字）
                            ├─ 定位（locator：章节 / 页码 / 表号）
                            ├─ 打开原文（url 外链）
                            └─ ↩ 回引位置 1.1.3 / 2.1  ──点击──▶ 回到正文该段

三个能力：
  1. build   ：渲染可跳转索引（正文角标→索引条目，索引→原文外链/回跳正文）
  2. audit   ：校验台账完整性 + 渲染闭环（anchor 与 bookmark 必须配对）
  3. quote   ：校验「原文摘录」是否真的出现在被引用的正文段落里（防挂羊头）

用法：
    python traceability.py build  报告.docx --sources sources.yaml
    python traceability.py audit  报告.docx --sources sources.yaml
    python traceability.py survey 报告.docx            # 只列出所有角标与所在小节

依赖：python-docx、pyyaml
"""
import os
import re
import sys
import copy
import argparse

from docx import Document
from docx.shared import Pt, RGBColor
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.opc.constants import RELATIONSHIP_TYPE as RT

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

CITE_RE = re.compile(r"\[(S\d{1,3})\]")
SEC_RE = re.compile(r"^\s*(\d+(?:\.\d+){1,3})(?=[\s、.．])")
SEC1_RE = re.compile(r"^\s*(\d{1,2})[、.．]\s*\S")
CN_SEC_RE = re.compile(r"^\s*([一二三四五六七八九十]+)、")
CN_NUM = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5",
          "六": "6", "七": "7", "八": "8", "九": "9", "十": "10"}


def all_paragraphs(doc):
    """正文段落 + 表格单元格段落（doc.paragraphs 不含表格内段落）。"""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    out = []
    body = doc.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            out.append(Paragraph(child, doc))
        elif child.tag == qn("w:tbl"):
            t = Table(child, doc)
            for row in t.rows:
                for cell in row.cells:
                    out.extend(cell.paragraphs)
    return out


def _epath(el):
    """元素在文档中的唯一 XPath，用作稳定的身份标识。"""
    try:
        return el.getroottree().getpath(el)
    except Exception:
        return str(id(el))


def _index_para_ids(doc):
    """来源索引区段落路径集合（其中的 [S#] 是书签目标，不是引用）。"""
    start, end = _find_index_area(doc)
    if start is None:
        return set()
    ps = doc.paragraphs
    return {_epath(ps[i]._p) for i in range(start, min(end or len(ps), len(ps)))}


# ================================================================ 台账加载
def load_sources(path):
    """读取 sources.yaml，返回 {S#: {…}}；兼容 registry.yaml 内嵌 sources 段。"""
    if yaml is None:
        raise RuntimeError("未安装 pyyaml：pip install pyyaml")
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if "sources" in data:
        data = data["sources"] or {}
    out = {}
    for k, v in data.items():
        kk = str(k).strip()
        if not kk.upper().startswith("S"):
            continue
        v = v or {}
        out[kk.upper()] = {
            "type": v.get("type", ""),
            "title": v.get("title") or v.get("出处", ""),
            "doc_no": v.get("doc_no", ""),
            "date": str(v.get("date", "")),
            "level": v.get("level", ""),
            "url": v.get("url", ""),
            "locator": v.get("locator") or v.get("定位", ""),
            "quote": (v.get("quote") or "").strip(),
            "quote_type": v.get("quote_type", "直接引文"),
            "cited_at": v.get("cited_at") or [],
            "note": v.get("note", ""),
        }
    return out


# ================================================================ 低层 XML
def _run_text(run_el):
    return "".join(t.text or "" for t in run_el.findall(qn("w:t")))


def _make_run(text, rPr=None):
    r = OxmlElement("w:r")
    if rPr is not None:
        r.append(copy.deepcopy(rPr))
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    return r


def _merge_runs(paragraph):
    """段落内跑合并：用于角标被拆散的极端情形（保留首 run 格式）。"""
    runs = paragraph._p.findall(qn("w:r"))
    if len(runs) < 2:
        return
    full = "".join(_run_text(r) for r in runs)
    head = runs[0]
    for r in runs[1:]:
        r.getparent().remove(r)
    for t in head.findall(qn("w:t")):
        head.remove(t)
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = full
    head.append(t)


def _split_cites(text):
    """把文本切为 [("text", 普通片段) | ("S3", "[S3]"), …]。"""
    out, pos = [], 0
    for m in CITE_RE.finditer(text):
        if m.start() > pos:
            out.append(("text", text[pos:m.start()]))
        out.append((m.group(1).upper(), m.group(0)))
        pos = m.end()
    if pos < len(text):
        out.append(("text", text[pos:]))
    return out


class _Ids:
    """书签 id 分配器：必须全文唯一且为整数。"""

    def __init__(self, doc):
        mx = 0
        for el in doc.element.body.iter(qn("w:bookmarkStart")):
            try:
                mx = max(mx, int(el.get(qn("w:id")) or 0))
            except ValueError:
                pass
        self._n = mx + 1

    def next(self):
        self._n += 1
        return self._n


def _style_rpr(size=None, color=None, underline=True, base=None):
    """构造 run 属性：可继承 base rPr。"""
    if base is not None:
        rPr = copy.deepcopy(base)
    else:
        rPr = OxmlElement("w:rPr")
    if size:
        for tag in ("w:sz", "w:szCs"):
            el = rPr.find(qn(tag))
            if el is None:
                el = OxmlElement(tag)
                rPr.append(el)
            el.set(qn("w:val"), str(int(size * 2)))
    if color:
        el = rPr.find(qn("w:color"))
        if el is None:
            el = OxmlElement("w:color")
            rPr.append(el)
        el.set(qn("w:val"), color)
    if underline:
        el = rPr.find(qn("w:u"))
        if el is None:
            el = OxmlElement("w:u")
            rPr.append(el)
        el.set(qn("w:val"), "dotted")   # 虚下划线：提示可点，不破坏版式
    return rPr


def add_bookmark(paragraph, name, ids):
    bid = ids.next()
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(bid))
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(bid))
    p = paragraph._p
    ppr = p.find(qn("w:pPr"))
    if ppr is not None:
        ppr.addnext(start)
    else:
        p.insert(0, start)
    p.append(end)
    return bid


def _hyperlink_element(text, anchor=None, rid=None, size=None, color=None,
                       underline=True, base_rpr=None, bold=False):
    hl = OxmlElement("w:hyperlink")
    if anchor:
        hl.set(qn("w:anchor"), anchor)
    if rid:
        hl.set(qn("r:id"), rid)
    r = OxmlElement("w:r")
    rPr = _style_rpr(size=size, color=color, underline=underline, base=base_rpr)
    if bold:
        el = OxmlElement("w:b")
        rPr.append(el)
    r.append(rPr)
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    hl.append(r)
    return hl


def add_internal_link(paragraph, text, anchor, size=None, color=None,
                      underline=True, base_rpr=None):
    el = _hyperlink_element(text, anchor=anchor, size=size, color=color,
                            underline=underline, base_rpr=base_rpr)
    paragraph._p.append(el)
    return el


def add_external_link(paragraph, text, url, size=None, color="1F5FA8",
                      underline=True, base_rpr=None):
    rid = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    el = _hyperlink_element(text, rid=rid, size=size, color=color,
                            underline=underline, base_rpr=base_rpr)
    paragraph._p.append(el)
    return el


def add_run(paragraph, text, size=None, bold=False, color=None, base_rpr=None):
    r = OxmlElement("w:r")
    r.append(_style_rpr(size=size, color=color, underline=False, base=base_rpr))
    if bold:
        r.find(qn("w:rPr")).append(OxmlElement("w:b"))
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    paragraph._p.append(r)
    return r


# ================================================================ 正文角标 → 链接
def _first_heading_idx(paras):
    for i, p in enumerate(paras):
        if _heading_label(p, (p.text or "").strip()):
            return i
    return 0


def _heading_label(p, t):
    """判定段落是否小节标题，返回小节号或 None。"""
    if not t or len(t) > 60 or CITE_RE.search(t):
        return None
    styled = (p.style is not None and p.style.name
              and p.style.name.lower().startswith("heading"))
    if not styled:
        # fallback：排除编号列表项（"1. 观点"）、以量词/百分比结尾的句子
        if re.match(r"^\d{1,2}\s*[.．、]\s+\S", t):
            return None
        if t.endswith(("）", ")", "。", "；", "%")):
            return None
        if re.search(r"(亿元|万元|元|%|pp|倍)$", t):
            return None
        if not re.search(r"[\u4e00-\u9fa5]", t):
            return None
    m = SEC_RE.match(t) or SEC1_RE.match(t)
    if m:
        return m.group(1)
    mc = CN_SEC_RE.match(t)
    if mc:
        return CN_NUM.get(mc.group(1), mc.group(1))
    return None


def _current_section(texts):
    """返回 {para_idx: section_label}，用于把角标归到小节。"""
    out, cur = {}, ""
    for i, p in enumerate(texts):
        lab = _heading_label(p, (p.text or "").strip())
        if lab:
            cur = lab
        out[i] = cur
    return out


def bind_citations(doc, sources, skip_ids=None, link_color=None, underline=True,
                   verbose=False):
    """把正文中所有 [S#] 变成内部超链接（anchor=src_S#）。

    返回 citations: {S#: [小节号, …]}
    """
    skip_ids = set(_index_para_ids(doc))
    ids = _Ids(doc)
    citations = {}
    paras = all_paragraphs(doc)
    sec_of = _current_section(paras)
    # 记录小节书签（供索引回跳），同名只建一次
    sec_bookmarked = {}

    for pi, p in enumerate(paras):
        if _epath(p._p) in skip_ids:
            continue
        txt = p.text or ""
        if not CITE_RE.search(txt):
            continue

        # 若角标被拆在两个 run 里（[S 与 3]），先合并整段为一个 run
        if not any(CITE_RE.search(_run_text(r)) for r in p._p.findall(qn("w:r"))):
            _merge_runs(p)

        for run_el in list(p._p.findall(qn("w:r"))):
            text = _run_text(run_el)
            if not CITE_RE.search(text):
                continue
            rPr = run_el.find(qn("w:rPr"))
            for kind, seg in _split_cites(text):
                if kind == "text":
                    new_el = _make_run(seg, rPr)
                else:
                    new_el = _hyperlink_element(seg, anchor=f"src_{kind}",
                                                color=link_color,
                                                underline=underline,
                                                base_rpr=rPr)
                run_el.addprevious(new_el)
            run_el.getparent().remove(run_el)

        # 记录引用位置：显示用小节号，跳转用该段落自身书签（精确到段）
        for sid in set(x.upper() for x in CITE_RE.findall(txt)):
            sec = sec_of.get(pi, "")
            label = sec or ("封面/前置" if _first_heading_idx(paras) > pi else f"第{pi + 1}段")
            bucket = citations.setdefault(sid, [])
            if any(isinstance(x, dict) and x["label"] == label for x in bucket):
                continue                      # 同一小节只保留首个引用点
            anchor = f"cite_{sid}_{len(bucket) + 1}"
            add_bookmark(p, anchor, ids)
            bucket.append({"label": label, "anchor": anchor})

    # 给小节标题建书签，供索引回跳
    for pi, p in enumerate(paras):
        sec = sec_of.get(pi, "")
        if not sec or sec in sec_bookmarked:
            continue
        t = (p.text or "").strip()
        if t.startswith(sec) and len(t) < 60:
            add_bookmark(p, f"sec_{sec}", ids)
            sec_bookmarked[sec] = True

    if verbose:
        for sid in sorted(citations, key=lambda x: int(x[1:])):
            print(f"  {sid}: " + ", ".join(l['label'] if isinstance(l, dict) else str(l)
                                         for l in citations[sid]) or '—')
    return citations


# ================================================================ 渲染来源索引
def _fmt_date(d):
    return str(d or "")


def render_index(doc, sources, citations, size=8.5, ids=None,
                 with_quote=True, title=None, after_el=None, bookmarks=None):
    """渲染来源索引区，逐条含原文摘录 + 定位 + 外链 + 回跳。

    after_el：若给出，则整块移动到该元素之后（同文档内移动，超链接关系有效）。
    """
    ids = ids or _Ids(doc)
    if bookmarks is None:
        bookmarks = {el.get(qn("w:name")) for el in doc.element.body.iter(qn("w:bookmarkStart"))}
    made = []
    if title:
        h = doc.add_paragraph()
        r = h.add_run(title)
        r.font.size = Pt(15)
        r.font.bold = True
        r.font.name = "Arial"
        r._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")
        r.font.color.rgb = RGBColor(0x1F, 0x5F, 0xA8)
        made.append(h)

    ordered = sorted(sources.items(), key=lambda kv: int(kv[0][1:]))
    for sid, s in ordered:
        p = doc.add_paragraph()
        made.append(p)
        p.paragraph_format.space_before = Pt(4)
        p.paragraph_format.space_after = Pt(2)
        add_bookmark(p, f"src_{sid}", ids)          # ★ 正文角标跳转目标

        add_run(p, f"[{sid}] ", size=size, bold=True)
        head = " ｜ ".join(x for x in [
            s.get("type", ""),
            s.get("title", ""),
            (f"公告编号 {s['doc_no']}" if s.get("doc_no") else ""),
            (f"{_fmt_date(s.get('date'))}" if s.get("date") else ""),
            (f"等级 {s['level']}" if s.get("level") else ""),
        ] if x)
        add_run(p, head, size=size)

        # 定位行
        if s.get("locator"):
            p2 = doc.add_paragraph()
            made.append(p2)
            p2.paragraph_format.space_before = Pt(0)
            p2.paragraph_format.space_after = Pt(1)
            p2.paragraph_format.left_indent = Pt(size * 2)
            add_run(p2, "定位：", size=size, bold=True)
            add_run(p2, s["locator"], size=size)

        # ★ 原文摘录
        if with_quote and s.get("quote"):
            p3 = doc.add_paragraph()
            made.append(p3)
            p3.paragraph_format.space_before = Pt(0)
            p3.paragraph_format.space_after = Pt(1)
            p3.paragraph_format.left_indent = Pt(size * 2)
            add_run(p3, "原文：", size=size, bold=True)
            add_run(p3, f"“{s['quote']}”", size=size)
            if s.get("quote_type") and s["quote_type"] != "直接引文":
                add_run(p3, f"（{s['quote_type']}）", size=size, color="666666")

        # 链接行：外链 + 回跳
        p4 = doc.add_paragraph()
        made.append(p4)
        p4.paragraph_format.space_before = Pt(0)
        p4.paragraph_format.space_after = Pt(4)
        p4.paragraph_format.left_indent = Pt(size * 2)
        if s.get("url"):
            add_internal_or_external(p4, "打开原文 ↗", s["url"], size=size)
            add_run(p4, "    ", size=size)
        locs = citations.get(sid) or []
        if locs:
            add_run(p4, "↩ 回引位置（点击直达引用处）：", size=size, bold=True)
            for k, loc in enumerate(locs):
                if k:
                    add_run(p4, " · ", size=size)
                if isinstance(loc, dict):
                    label, anchor = loc.get("label", ""), loc.get("anchor")
                else:
                    label, anchor = str(loc), f"sec_{loc}"
                if anchor:
                    add_internal_link(p4, label, anchor, size=size,
                                      color="1F5FA8", underline=False)
                else:
                    add_run(p4, label, size=size)
        else:
            add_run(p4, "（正文未直接引用，仅作背景核对）", size=size, color="666666")
        if s.get("note"):
            add_run(p4, f"    备注：{s['note']}", size=size, color="666666")

    if after_el is not None:
        prev = after_el
        for p in made:
            prev.addnext(p._p)
            prev = p._p
    return made


def add_internal_or_external(paragraph, text, url, size=None, color="1F5FA8"):
    if re.match(r"^https?://", url or ""):
        return add_external_link(paragraph, text, url, size=size, color=color)
    # 本地文件或公告编号：仅文本加粗提示
    return add_run(paragraph, text, size=size, color=color, bold=False)


# ================================================================ 校验
def audit(doc_or_path, sources, check_quote=True):
    """返回 (blockers, warns, stats)。"""
    doc = Document(doc_or_path) if isinstance(doc_or_path, str) else doc_or_path
    blockers, warns = [], []
    idx_ids = _index_para_ids(doc)

    # 1) 正文角标 vs 台账（索引区自身不计入引用）
    body_sids, quote_probe = {}, {}
    sec = ""
    for p in all_paragraphs(doc):
        if _epath(p._p) in idx_ids:
            continue
        t = p.text or ""
        m = SEC_RE.match(t.strip())
        if m and len(t.strip()) < 80:
            sec = m.group(1)
        for sid in CITE_RE.findall(t):
            body_sids.setdefault(sid.upper(), []).append((sec, t))
    for t in doc.tables:
        cells = " ".join(c.text for r in t.rows for c in r.cells)
        for sid in CITE_RE.findall(cells):
            body_sids.setdefault(sid.upper(), []).append(("表格", cells))

    if not body_sids:
        blockers.append("未发现任何 [S#] 角标：报告缺少溯源标记")
    for sid in sorted(body_sids, key=lambda x: int(x[1:])):
        if sid not in sources:
            blockers.append(f"{sid} 在正文被引用，但 sources.yaml 无该条目")
    for sid in sorted(sources, key=lambda x: int(x[1:])):
        s = sources[sid]
        missing = []
        if not s.get("type"):
            missing.append("type")
        if not s.get("title"):
            missing.append("title(出处)")
        if not s.get("date"):
            missing.append("date(发布日期)")
        if not s.get("locator"):
            missing.append("locator(原文定位：章节/页码)")
        if not s.get("quote"):
            missing.append("quote(原文摘录)")
        if missing:
            blockers.append(f"{sid} 台账缺字段：{'、'.join(missing)}")

    # 2) 渲染闭环：每个角标必须是 anchor 超链接，且书签存在
    anchors = set()
    bookmarks = set()
    for el in doc.element.body.iter(qn("w:bookmarkStart")):
        bookmarks.add(el.get(qn("w:name")))
    for hl in doc.element.body.iter(qn("w:hyperlink")):
        a = hl.get(qn("w:anchor"))
        if a:
            anchors.add(a)
    for sid in body_sids:
        if f"src_{sid}" not in anchors:
            blockers.append(f"{sid} 角标未渲染为可点击链接（anchor 缺失）")
        if f"src_{sid}" not in bookmarks:
            blockers.append(f"{sid} 索引条目书签缺失（src_{sid}），链接将失效")
    dead = sorted(a for a in anchors if a not in bookmarks)
    if dead:
        blockers.append(f"存在 {len(dead)} 个失效内部链接（点击无反应）：{', '.join(dead[:8])}"
                        + ("…" if len(dead) > 8 else ""))

    # 3) 原文摘录是否真的对得上引用段落（防挂羊头）
    if check_quote:
        for sid, hits in body_sids.items():
            s = sources.get(sid) or {}
            q = s.get("quote") or ""
            if not q or s.get("quote_type") == "数据表":
                continue
            frag = _key_fragment(q)
            if not frag:
                continue
            if not any(frag in _clean(t) for _, t in hits):
                warns.append(
                    f"{sid} 原文摘录片段「{frag}」未出现在引用段落中"
                    "（可能为转述、跨段引用或张冠李戴，需人工确认）")

    stats = {
        "cited": len(body_sids),
        "defined": len(sources),
        "anchors": len([a for a in anchors if a.startswith("src_")]),
        "bookmarks": len([b for b in bookmarks if b and b.startswith("src_")]),
        "quotes": len([1 for s in sources.values() if s.get("quote")]),
    }
    return blockers, warns, stats


def _clean(s):
    """去标点与空白，用于跨标点的引文比对。"""
    return re.sub(r"[\s“”\"'‘’（）()《》〈〉「」【】，。；：、,.;:!?—\-…]", "", s or "")


def _key_fragment(quote, n=10):
    """取引文中最具辨识度的 n 字连续片段（去标点空白）。"""
    q = _clean(quote)
    if len(q) <= n:
        return q
    # 从引文 1/3 处起取，避开"公司表示"这类套话开头
    start = max(0, len(q) // 3 - 2)
    return q[start:start + n]


# ================================================================ CLI
def _find_index_area(doc):
    """定位已存在的来源索引区（'来源索引'标题 → 免责声明前）。"""
    start = None
    for i, p in enumerate(doc.paragraphs):
        if "来源索引" in (p.text or "") and len(p.text) < 20:
            start = i
            break
    if start is None:
        return None, None
    end = len(doc.paragraphs)
    for i in range(start + 1, len(doc.paragraphs)):
        t = (doc.paragraphs[i].text or "").strip()
        if t.startswith(("免责", "评级标准", "分析师声明", "信息披露")):
            end = i
            break
    return start, end


def _strip_index_area(doc):
    """删除旧索引条目（保留标题），返回被删段落 id 集合之外的清理结果。"""
    start, end = _find_index_area(doc)
    if start is None:
        return 0
    removed = 0
    for p in list(doc.paragraphs[start + 1:end]):
        p._p.getparent().remove(p._p)
        removed += 1
    return removed


def cmd_build(args):
    doc = Document(args.docx)
    sources = load_sources(args.sources)
    removed = _strip_index_area(doc)
    # 标记索引区段落（重建后也需跳过，避免角标自链接）
    start, end = _find_index_area(doc)
    citations = bind_citations(doc, sources, verbose=args.verbose)
    bms = {el.get(qn("w:name")) for el in doc.element.body.iter(qn("w:bookmarkStart"))}
    # 在索引标题之后插入条目
    if start is not None:
        anchor_p = doc.paragraphs[start]
        render_index(doc, sources, citations, title=None, after_el=anchor_p._p,
                     bookmarks=bms)
    else:
        render_index(doc, sources, citations, title="来源索引", bookmarks=bms)
    doc.save(args.docx if not args.out else args.out)
    print(f"[OK] 已渲染可跳转溯源：{args.docx if not args.out else args.out}")
    print(f"     清除旧条目 {removed} 段；角标 {len(citations)} 类；"
          f"台账 {len(sources)} 条")
    if args.verbose:
        for sid in sorted(citations, key=lambda x: int(x[1:])):
            print(f"     {sid} ← " + ", ".join(l['label'] if isinstance(l, dict) else str(l)
                                             for l in citations[sid]))
    return 0


def cmd_audit(args):
    sources = load_sources(args.sources)
    blockers, warns, stats = audit(args.docx, sources)
    print("=" * 68)
    print(f"一键溯源审计：{os.path.basename(args.docx)}")
    print(f"角标 {stats['cited']} 类 / 台账 {stats['defined']} 条 / "
          f"锚点 {stats['anchors']} / 书签 {stats['bookmarks']} / "
          f"原文摘录 {stats['quotes']} 条")
    print("=" * 68)
    for b in blockers:
        print(f"[BLOCKER] {b}")
    for w in warns:
        print(f"[WARN]    {w}")
    if not blockers and not warns:
        print("PASS：台账完整、链接闭环、原文可核。")
    print(f"\n合计 BLOCKER {len(blockers)} / WARN {len(warns)}")
    return 1 if blockers else 0


def cmd_survey(args):
    doc = Document(args.docx)
    idx_ids = _index_para_ids(doc)
    sec = ""
    print(f"{'角标':<6}{'小节':<10}引用片段")
    print("-" * 68)
    for p in all_paragraphs(doc):
        if _epath(p._p) in idx_ids:
            continue
        t = (p.text or "").strip()
        lab = _heading_label(p, t)
        if lab:
            sec = lab
        for sid in CITE_RE.findall(t):
            snippet = t[:42].replace("\n", " ")
            print(f"{sid:<6}{sec or '—':<10}{snippet}…")
    return 0


def cmd_scaffold(args):
    """按正文角标生成 sources.yaml 骨架：引用位置与线索自动填，原文待补。"""
    doc = Document(args.docx)
    idx_ids = _index_para_ids(doc)
    paras = all_paragraphs(doc)
    sec_of = _current_section(paras)
    found = {}
    for pi, p in enumerate(paras):
        if _epath(p._p) in idx_ids:
            continue
        t = (p.text or "").strip()
        for sid in CITE_RE.findall(t):
            sid = sid.upper()
            rec = found.setdefault(sid, {"secs": [], "hint": ""})
            sec = sec_of.get(pi, "")
            if sec and sec not in rec["secs"]:
                rec["secs"].append(sec)
            if not rec["hint"] and len(t) > 12:
                rec["hint"] = re.sub(r"\[S\d+\]", "", t)[:70]

    lines = ["# sources.yaml —— 溯源台账（由 traceability.py scaffold 生成）",
             "# 填写规则：quote 必须是原文逐字摘录（Ctrl+F 可命中）；locator 精确到章节/页码/段；",
             "#          找不到原文 → 改标 [本报告推断]/[转引]，不得挂 L1。",
             "sources:"]
    for sid in sorted(found, key=lambda x: int(x[1:])):
        rec = found[sid]
        lines += [
            f"  {sid}:",
            '    type: ""            # 一手公告 / 交易所行情 / 行业协会 / 券商研报 / 媒体',
            '    title: ""           # 出处全称',
            '    doc_no: ""          # 公告编号（有则填）',
            '    date: ""            # YYYY-MM-DD',
            '    level: ""           # L1—L5',
            '    locator: ""         # 第X节/第X页/第X段',
            '    quote: ""           # ★ 原文逐字摘录（数据类填数字原值）',
            '    quote_type: "直接引文"',
            '    url: ""',
            f'    cited_at: {rec["secs"]}',
            f'    note: "线索：{rec["hint"]}"',
        ]
    out = args.out or "sources_draft.yaml"
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[OK] 台账骨架已生成：{out}")
    print(f"     角标 {len(found)} 类；请逐条补 type/title/date/locator/quote")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="研报角标一键溯源（build/audit/survey）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="渲染可跳转来源索引")
    b.add_argument("docx")
    b.add_argument("--sources", required=True)
    b.add_argument("--out")
    b.add_argument("-v", "--verbose", action="store_true")
    b.set_defaults(func=cmd_build)

    a = sub.add_parser("audit", help="审计台账与跳转闭环")
    a.add_argument("docx")
    a.add_argument("--sources", required=True)
    a.set_defaults(func=cmd_audit)

    sc = sub.add_parser("scaffold", help="按正文角标生成台账骨架")
    sc.add_argument("docx")
    sc.add_argument("--out", default=None)
    sc.set_defaults(func=cmd_scaffold)

    s = sub.add_parser("survey", help="列出全部角标及所在小节")
    s.add_argument("docx")
    s.set_defaults(func=cmd_survey)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
