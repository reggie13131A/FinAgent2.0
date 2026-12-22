#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
研报交付门禁校验器（skills2.0 / ch0 §9）
=========================================
对 .docx 研报初稿执行 BLOCKER / WARN / PASS 三级校验。
任一 BLOCKER 未清零 → 不得作为"可对外稿"交付（整篇应标 DRAFT）。

用法：
    python validate_report.py 报告.docx
    python validate_report.py 报告.docx --registry registry.yaml --strict
    python validate_report.py 报告.docx --json out.json

退出码：0 = 无 BLOCKER；1 = 存在 BLOCKER；2 = 文件/依赖错误。

依赖：python-docx（pip install python-docx）
"""
import argparse
import json
import os
import re
import sys

try:
    from docx import Document
except Exception as exc:  # pragma: no cover
    print(f"[FATAL] 需要 python-docx: {exc}")
    sys.exit(2)

BLOCK = []
WARN = []
INFO = []

BR = "\u2022"   # •
MID = "\u00b7"  # ·

PLACEHOLDERS = ["XX证券", "待排版", "待补", "占位", "TBD", "（待"]
REQUIRED_SECTIONS = ["核心观点", "风险提示", "目录", "来源索引", "免责", "评级"]
RATING_BANDS = [  # (名称关键词, 下限, 上限) 隐含涨幅
    ("买入", 0.15, 9.99), ("强烈推荐", 0.15, 9.99),
    ("增持", 0.05, 0.15), ("推荐", 0.05, 0.15),
    ("中性", -0.05, 0.05), ("持有", -0.05, 0.05),
    ("减持", -9.99, -0.05), ("卖出", -9.99, -0.05),
]


def add(level, code, msg, detail=None):
    rec = {"code": code, "msg": msg}
    if detail:
        rec["detail"] = detail
    (BLOCK if level == "BLOCKER" else WARN if level == "WARN" else INFO).append(rec)


def _idx_start(doc):
    """来源索引区起始段号（索引区是元数据，不参与正文类检查）。"""
    for i, p in enumerate(doc.paragraphs):
        t = (p.text or "").strip()
        if t.startswith("来源索引"):
            return i
    return None


def para_texts(doc, skip_index=False):
    rows = [(i, p.text.strip()) for i, p in enumerate(doc.paragraphs)]
    if skip_index:
        cut = _idx_start(doc)
        if cut is not None:
            rows = [(i, t) for i, t in rows if i < cut]
    return rows


def norm(s):
    return re.sub(r"\s+", "", s or "")


def to_num(s):
    if s is None:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", str(s).replace(",", ""))
    return float(m.group()) if m else None


# ---------------------------------------------------------------- 1. 角标闭环
def check_citations(doc):
    texts = para_texts(doc)
    idx_start = None
    for i, t in texts:
        if t.startswith("来源索引") or norm(t) in ("来源索引", "来源索引与待尽调清单"):
            idx_start = i
            break
    table_txt = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    body = "\n".join(t for i, t in texts if idx_start is None or i < idx_start) + "\n" + table_txt
    index_part = "\n".join(t for i, t in texts if idx_start is not None and i >= idx_start)

    body_ids = re.findall(r"\[S(\d+)\]", body)
    index_ids = re.findall(r"\[S(\d+)\]", index_part)

    if not body_ids:
        add("BLOCKER", "B01", "正文未发现任何 [S#] 来源角标")
        return
    if idx_start is None:
        add("BLOCKER", "B01", "未找到『来源索引』章节，角标无法闭环")
        return

    bs, is_ = set(body_ids), set(index_ids)
    missing = sorted(bs - is_, key=int)
    orphan = sorted(is_ - bs, key=int)
    dup = sorted({x for x in body_ids if body_ids.count(x) > 1}, key=int)

    if missing:
        add("BLOCKER", "B01",
            f"有 {len(missing)} 个角标在文末无对应索引条目（角标空转）",
            f"[S{'], [S'.join(missing)}]")
    if orphan:
        add("BLOCKER", "B01",
            f"索引中有 {len(orphan)} 个编号正文未引用（冗余编号）",
            f"[S{'], [S'.join(orphan)}]")
    if idx_start is not None and len(index_ids) < 5 and len(bs) > 5:
        add("BLOCKER", "B01",
            f"正文 {len(bs)} 个角标，索引仅解析到 {len(index_ids)} 条，疑似『主要来源』泛述替代逐条索引")

    # B02 四要素
    bad = []
    for line in index_part.split("\n"):
        if not re.match(r"^\[S\d+\]", line.strip()):
            continue
        if any(k in line for k in ("类型", "出处", "取数")):
            lacks = [k for k in ("类型", "出处", "取数") if k not in line]
        else:
            # 新格式：type ｜ title ｜ date ｜ level
            parts = [x for x in line.split("｜") if x.strip()]
            lacks = []
            if len(parts) < 3:
                lacks.append("出处")
            if not re.search(r"20\d{2}-\d{2}-\d{2}", line):
                lacks.append("取数")
            if not re.search(r"L[1-5]", line):
                lacks.append("等级")
        if lacks:
            bad.append((line[:40], lacks))
    if bad:
        add("BLOCKER", "B02", f"{len(bad)} 条索引缺四要素（类型/出处/取数）",
            "; ".join(f"{t}...缺{k}" for t, k in bad[:5]))


# ---------------------------------------------------------------- 2. 占位符
def check_placeholders(doc):
    hits = []
    for i, t in para_texts(doc, skip_index=True):
        for p in PLACEHOLDERS:
            if p in t:
                hits.append((i, p, t[:40]))
    for ti, table in enumerate(doc.tables):
        for r in table.rows:
            for c in r.cells:
                for p in PLACEHOLDERS:
                    if p in c.text:
                        hits.append((f"table{ti}", p, c.text[:30]))
    if hits:
        add("BLOCKER", "B16", f"发现 {len(hits)} 处占位符（可对外稿须清零，否则整篇标 DRAFT）",
            "; ".join(f"{w}:{x}" for _, w, x in hits[:6]))


# ---------------------------------------------------------------- 3. 图表编号
def check_figure_numbering(doc):
    texts = para_texts(doc)
    skip = _meta_idx(texts)
    figs, tabs = [], []
    for i, t in texts:
        if i in skip:
            continue
        m = re.match(r"^图\s*(\d+)", t)
        if m:
            figs.append((i, int(m.group(1)), t))
        m = re.match(r"^表\s*(\d+)", t)
        if m:
            tabs.append((i, int(m.group(1)), t))

    for label, seq in (("图", figs), ("表", tabs)):
        nums = [n for _, n, _ in seq]
        if nums and nums != list(range(1, len(nums) + 1)):
            add("BLOCKER", "B14",
                f"{label}编号未按出现顺序连续递增（出现顺序：{nums}）",
                "应改为 1..n 自动编号")

    if not tabs and doc.tables:
        add("BLOCKER", "B14",
            f"文档有 {len(doc.tables)} 张表，但没有任何『表 N + 表题』（表无编号表题）")
    elif tabs and len(tabs) < len(doc.tables):
        add("BLOCKER", "B14",
            f"表格数 {len(doc.tables)} > 表题数 {len(tabs)}，部分表格无表号表题")

    # B15 图下来源行
    no_src = []
    for i, n, t in figs:
        nxt = dict(texts).get(i + 1, "")
        if not (nxt.startswith("资料来源") or nxt.startswith("数据来源") or nxt.startswith("注")):
            no_src.append(f"图{n}")
    if no_src:
        add("BLOCKER", "B15", f"{len(no_src)} 张图缺『资料来源』行（须含 [S#]）", ", ".join(no_src))


# ---------------------------------------------------------------- 3b. 图表强制（B26/B27）
# 内容驱动的配额：不是"每章凑一张"，而是"有这类数据就必须有这张图"。
FIG_TREND = ("折线", "柱状", "条形", "组合", "面积")
FIG_STRUCT = ("饼图", "环形")
FIG_HEAT = ("热力",)
FIG_MINI = ("迷你图",)
FIG_EXTRA = ("瀑布", "堆叠", "散点")


def _meta_idx(texts):
    """图表目录 / 来源索引 等元数据区的段号集合：其"图 N/表 N/[S#]"不是正文引用。"""
    skip, in_fig_idx, in_src_idx = set(), False, False
    for i, t in texts:
        if t.strip() == "图表目录":
            in_fig_idx, in_src_idx = True, False
            skip.add(i)
            continue
        if t.startswith("来源索引"):
            in_src_idx, in_fig_idx = True, False
            skip.add(i)
            continue
        if in_fig_idx:
            if t.startswith(("一、", "二、", "三、", "四、", "五、", "六、")):
                in_fig_idx = False
            else:
                skip.add(i)
                continue
        if in_src_idx:
            skip.add(i)
    return skip


def _body_image_count(doc):
    """正文（不含表格单元格）内的图片数，用于发现"有图无图题"。"""
    n = 0
    for p in doc.paragraphs:
        if p._p.findall('.//{http://schemas.openxmlformats.org/drawingml/2006/main}blip'):
            n += 1
    return n


def _chapter_of(texts):
    """段号 → 一级章节名（用于判断图落在哪一章）。"""
    out, cur = {}, ""
    for i, t in texts:
        if t.startswith(("一、", "二、", "三、", "四、", "五、", "六、")) and len(t) < 40:
            cur = t
        out[i] = cur
    return out


def check_figure_quota(doc, min_figs=6):
    texts = para_texts(doc)
    skip = _meta_idx(texts)
    figs = [(i, int(re.match(r"^图\s*(\d+)", t).group(1)), t)
            for i, t in texts
            if i not in skip and re.match(r"^图\s*(\d+)", t)]
    caps = [t for _, _, t in figs] + [c for _, c in getattr(doc, "_tabs_meta", [])]
    tab_caps = [t for i, t in texts if re.match(r"^表\s*\d+", t)]

    # B26-1 有图无题（裸图）
    n_img = _body_image_count(doc)
    if n_img > len(figs):
        add("BLOCKER", "B26",
            f"正文有 {n_img} 张图，但仅 {len(figs)} 个图题（存在裸图/无来源图）",
            "每张图须经 rb.chart()/rb.figure() 插入，自动带图号与资料来源")

    # B26-2 总量下限
    if len(figs) < min_figs:
        add("BLOCKER", "B26",
            f"全文仅 {len(figs)} 张图，低于本报告类型下限 {min_figs} 张",
            "按《版式与排版规范》§4.3 强制矩阵补图：趋势/结构/估值/情景/敏感性")

    # B26-3 章节分布（质地、财务、结论必配；投资逻辑建议配）
    ch = _chapter_of(texts)
    need = {"公司质地": False, "财务": False, "结论": False}
    for i, _n, _t in figs:
        name = ch.get(i, "")
        for k in need:
            if k in name:
                need[k] = True
    for k, ok in need.items():
        if not ok:
            add("BLOCKER", "B26", f"『{k}』章节没有任何图（该章数据形态决定必须配图）")
    if not any("投资逻辑" in ch.get(i, "") for i, _n, _t in figs):
        add("WARN", "B26", "『投资逻辑』章节无配图（预期差/驱动拆解建议用图表达）")

    # B26-4 图表目录
    if len(figs) >= 8 and "图表目录" not in "\n".join(t for _, t in texts):
        add("BLOCKER", "B26", f"图数 {len(figs)} ≥8，缺『图表目录』（rb.figure_index() 自动生成）")

    # B26-5 图题要素（期间/单位）
    lack = [f"图{n}" for _i, n, t in figs
            if not re.search(r"\d{4}|A—|E—|—|（.*?）", t)]
    if lack:
        add("WARN", "B26", f"{len(lack)} 个图题未写明期间或口径：{', '.join(lack[:6])}")

    # B27 图型覆盖（内容驱动：趋势/结构/热力/迷你图）
    pool = " ".join(caps + tab_caps)
    checks = [("趋势图（折线/柱状）", FIG_TREND, "ch3 财务长周期必须折线/柱状"),
              ("结构图（饼图/环形）", FIG_STRUCT, "ch1 分部收入结构必须环形/饼图"),
              ("热力图", FIG_HEAT, "ch3 敏感性矩阵必须热力图"),
              ("迷你图", FIG_MINI, "盈利预测表趋势列必须 sparkline")]
    for label, keys, why in checks:
        if not any(k in pool for k in keys):
            add("BLOCKER", "B27", f"缺{label}（{why}）")
    if not any(k in pool for k in FIG_EXTRA):
        add("WARN", "B27", "无瀑布/堆叠/散点图（SOTP 加总或多分部占比建议用瀑布/堆叠）")


# ---------------------------------------------------------------- 4. 格式脏点
def check_dirty(doc):
    trail = []
    longp = []
    for i, t in para_texts(doc):
        if not t:
            continue
        if t.endswith(BR) or t.endswith(MID):
            trail.append((i, t[-30:]))
        if len(t) > 250 and not re.match(r"^图\s*\d+|^表\s*\d+|^\[S\d+\]", t) and "｜" not in t:
            longp.append((i, len(t), t[:30]))
    if trail:
        add("BLOCKER", "B16", f"{len(trail)} 段以项目符号结尾（列表符号位置错误，应在段首）",
            "; ".join(f"#{i}…{x}" for i, x in trail[:5]))
    if longp:
        add("BLOCKER", "B17", f"{len(longp)} 个正文段超过 250 字（须拆分）",
            "; ".join(f"#{i}:{n}字" for i, n, _ in longp[:5]))

    longcell = 0
    for table in doc.tables:
        for r in table.rows:
            for c in r.cells:
                if len(c.text.strip()) > 15:
                    longcell += 1
    if longcell:
        add("WARN", "B17", f"表格内有 {longcell} 个单元格文字 >15 字（应改为短标签或移入正文）")


# ---------------------------------------------------------------- 5. 时点
def check_time(doc, cutoff):
    texts = para_texts(doc, skip_index=True)
    bad_year_end = []
    for i, t in texts:
        for m in re.finditer(r"(20\d{2})\s*年末", t):
            y = int(m.group(1))
            if cutoff and cutoff[:4] == str(y) and not cutoff.endswith("12-31"):
                bad_year_end.append(f"#{i}:{m.group(0)}")
    if bad_year_end:
        add("BLOCKER", "B10",
            f"{len(bad_year_end)} 处使用『XXXX年末』但报告截止日未到该年末（时点预支）",
            ", ".join(bad_year_end[:5]) + "；应改为实际统计期末（如 2026-09-30）")

    if cutoff:
        future = []
        for i, t in texts:
            for m in re.finditer(r"20\d{2}-\d{2}-\d{2}", t):
                if m.group(0) > cutoff and "预计" not in t and "计划" not in t:
                    future.append(f"#{i}:{m.group(0)}")
        if future:
            add("WARN", "B10", f"{len(future)} 处日期晚于数据截止日 {cutoff}（须确认是否『预计』）",
                ", ".join(future[:5]))


# ---------------------------------------------------------------- 6. 评级匹配
def parse_cover(doc):
    info = {}
    for table in doc.tables[:4]:
        flat = [c.text.strip() for r in table.rows for c in r.cells]
        if any(("评级" in x) or ("报告日期" in x) or ("版本" in x) for x in flat):
            cells = [c.text.strip() for c in table.rows[0].cells]
            vals = [c.text.strip() for c in table.rows[-1].cells] if len(table.rows) > 1 else []
            d = dict(zip(cells, vals))
            for k, v in d.items():
                info[k] = v
    return info


def _get(cover, key):
    for k, v in cover.items():
        if key in k:
            return v
    return ""


def check_rating(cover):
    rating = _get(cover, "评级")
    tp = _get(cover, "目标价")
    px = _get(cover, "当前股价")
    price = to_num(px)
    nums = re.findall(r"\d+(?:\.\d+)?", tp or "")
    if not rating or not price or len(nums) < 1:
        add("WARN", "B09", "无法解析『评级/目标价/当前股价』，评级分档未校验")
        return
    lo = float(nums[0])
    hi = float(nums[1]) if len(nums) > 1 else lo
    band = next((b for b in RATING_BANDS if b[0] in rating), None)
    if not band:
        add("WARN", "B09", f"评级『{rating}』不在默认分档表内，须自行声明标准")
        return
    imps = [x / price - 1 for x in (lo, hi)]
    in_band = all(band[1] <= v <= band[2] for v in imps)
    if not in_band:
        add("BLOCKER", "B09",
            f"评级『{rating}』与隐含空间不匹配：目标价 {lo:g}—{hi:g} 元 vs 现价 {price:g} 元 "
            f"→ 隐含 {imps[0]*100:.1f}%~{imps[1]*100:.1f}%，而该档位应为 {band[1]*100:.0f}%~{band[2]*100:.0f}%",
            "须改评级或改目标价（ch5 §5.3 F7）")


# ---------------------------------------------------------------- 7. 概率加权
def check_probability(doc, cover):
    for table in doc.tables:
        flat = norm(" ".join(c.text for r in table.rows for c in r.cells))
        if "概率" not in flat or "情景" not in flat:
            continue
        vals, probs, stated = [], [], None
        for r in table.rows[1:]:
            cells = [c.text.strip() for c in r.cells]
            if not cells:
                continue
            if "加权" in norm(cells[0]) or "合计" in norm(cells[0]):
                stated = to_num(cells[-1])
                continue
            v = to_num(cells[1]) if len(cells) > 1 else None
            p = to_num(cells[2]) if len(cells) > 2 else None
            if v is not None and p is not None:
                vals.append(v)
                probs.append(p / 100 if p > 1 else p)
        if not vals or not probs:
            continue
        total_p = sum(probs)
        weighted = sum(v * p for v, p in zip(vals, probs))
        if abs(total_p - 1) > 0.01:
            add("BLOCKER", "B07", f"情景概率合计 {total_p*100:.0f}%（应为 100%）")
        if stated is not None and abs(weighted - stated) > 0.1:
            add("BLOCKER", "B07", f"加权计算结果 {weighted:.1f} 与表内声明 {stated:.1f} 不一致")
        # 与封面目标价区间比对
        nums = re.findall(r"\d+(?:\.\d+)?", _get(cover, "目标价"))
        if len(nums) >= 2:
            lo, hi = float(nums[0]), float(nums[1])
            mid = (lo + hi) / 2
            if not (lo - 0.01 <= weighted <= hi + 0.01):
                add("BLOCKER", "B07",
                    f"概率加权值 {weighted:.1f} 不在声明区间 {lo:g}—{hi:g} 内")
            if abs(weighted - mid) > max(0.5, mid * 0.05):
                add("BLOCKER", "B07",
                    f"概率加权值 {weighted:.1f} ≠ 区间中枢 {mid:.1f}（声明机制与结果不一致）")
            over = [v for v in vals if v > hi + 0.01 or v < lo - 0.01]
            if over:
                add("BLOCKER", "B07",
                    f"情景值 {over} 越出声明区间 {lo:g}—{hi:g}")


# ---------------------------------------------------------------- 8. 数值复算（表内同比）
def check_table_math(doc):
    checked = 0
    for table in doc.tables:
        rows = [[c.text.strip() for c in r.cells] for r in table.rows]
        if len(rows) < 3:
            continue
        header = rows[0]
        years = [to_num(h) for h in header[1:]]
        for ri, row in enumerate(rows):
            label = norm(row[0])
            if label in ("同比", "同比增速", "yoy") or label.startswith("同比"):
                # 找上一行数值（营收或净利）
                base = None
                for rj in range(ri - 1, 0, -1):
                    cand = [to_num(x) for x in rows[rj][1:]]
                    if all(v is not None for v in cand):
                        base = cand
                        break
                if not base:
                    continue
                for k in range(1, len(row)):
                    stated = to_num(row[k])
                    if k - 1 >= len(base) or k - 2 < 0 or stated is None or base[k - 1] is None or base[k - 2] is None or k == 1:
                        continue
                    if abs(base[k - 1]) < 1e-6:
                        continue
                    calc = (base[k - 1] - base[k - 2]) / abs(base[k - 2]) * 100
                    if abs(calc - stated) > 0.5:
                        add("BLOCKER", "B05",
                            f"「{rows[ri-1][0]}」同比复算不符：表内 {stated}%，按基数为 {calc:.2f}%")
                    checked += 1
    if checked == 0:
        add("WARN", "B05", "未发现可复算的『同比』行（无法验证增速；建议预测表设同比行）")


# ---------------------------------------------------------------- 9. 结构性要件
def check_structure(doc):
    texts = [t for _, t in para_texts(doc)]
    joined = "\n".join(texts)
    for sec in REQUIRED_SECTIONS:
        if sec not in joined:
            add("BLOCKER", "B11", f"缺少必备章节/要件：『{sec}』")

    # 页眉页脚
    try:
        sec0 = doc.sections[0]
        hdr = "".join(p.text for p in sec0.header.paragraphs).strip()
        ftr = "".join(p.text for p in sec0.footer.paragraphs).strip()
        if not hdr:
            add("BLOCKER", "B11", "页眉为空（须含报告名/机构名，9pt 灰色）")
        if not ftr:
            add("BLOCKER", "B11", "页脚为空（须含页码与『请务必阅读正文之后的信息披露和免责申明』）")
    except Exception as e:
        add("WARN", "B11", f"页眉页脚读取失败：{e}")

    # TOC 域
    try:
        xml = doc.element.xml
        if "TOC" not in xml and "目录" in joined:
            add("BLOCKER", "B11", "目录为纯文本，未使用 Word TOC 域（无自动页码）")
    except Exception:
        pass

    # 盈利预测点值表（EPS + PE）
    has_fc = False
    for table in doc.tables:
        flat = norm(" ".join(c.text for r in table.rows for c in r.cells))
        if ("EPS" in flat or "每股收益" in flat) and ("PE" in flat or "市盈率" in flat):
            has_fc = True
            break
    if not has_fc:
        add("BLOCKER", "B12", "未找到『盈利预测点值表（含 EPS / PE 行）』——预测须点值化，不能只给区间")

    # 可比公司表
    has_peer = any("可比" in norm(" ".join(c.text for r in t.rows for c in r.cells)) for t in doc.tables)
    if not has_peer:
        add("BLOCKER", "B13", "未找到『可比公司估值对比表』（≥3 家，含 PE/PS/毛利率）")

    # 结论章自我掏空
    for i, t in para_texts(doc):
        if ("见文首" in t or "此处不重复" in t) and "核心观点" in t:
            add("BLOCKER", "B18", f"#{i} 结论章以『见文首/不重复』替代正文（须完整重述）")
            break

    # 免责三件
    if len(joined) > 0:
        if "分析师" not in joined and "声明" not in joined:
            add("WARN", "B11", "未见分析师声明（应含执业证书编号）")


# ---------------------------------------------------------------- 10. registry 一致性
def check_registry(doc, path):
    try:
        import yaml
    except Exception:
        add("WARN", "B04", "未安装 pyyaml，跳过 registry 一致性校验")
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            reg = yaml.safe_load(f) or {}
    except Exception as e:
        add("WARN", "B04", f"registry 读取失败：{e}")
        return None

    all_text = "\n".join(t for _, t in para_texts(doc))
    for key, var in (reg.get("vars") or {}).items():
        if not isinstance(var, dict):
            continue
        aliases = var.get("alias") or []
        for a in aliases:
            if a and a in all_text:
                break
        # 同族多值检测：别名指向其它值且文中同时出现
    # 关键预测值一致性：NP 系列是否出现两个不同取值
    pairs = []
    for key, var in (reg.get("vars") or {}).items():
        if not isinstance(var, dict):
            continue
        if str(var.get("period", "")).startswith("2026E") and var.get("unit") == "亿元":
            pairs.append((key, var.get("value")))
    if len(pairs) > 1:
        pass
    INFO.append({"code": "INFO", "msg": f"registry 载入 {len(reg.get('vars') or {})} 个变量"})
    return reg


# ---------------------------------------------------------------- 11. 归因标注（B19）
ATTR_WORDS = ["主动收缩", "主动压缩", "战略性收缩", "战略压缩", "主动调整业务结构",
              "被动流失", "战略性退出", "主动剥离"]
ATTR_TAGS = ["公司披露", "披露口径", "本报告推断", "转引", "待核验", "我方判断", "公司口径"]


def check_attribution(doc):
    bad = []
    for i, t in para_texts(doc, skip_index=True):
        if any(w in t for w in ATTR_WORDS):
            if not any(tag in t for tag in ATTR_TAGS):
                bad.append(f"#{i}:{t[:34]}")
    if bad:
        add("BLOCKER", "B19",
            f"{len(bad)} 处归因句未标三态（公司披露/本报告推断/转引），涉嫌把推断写成公司战略",
            " | ".join(bad[:3]))


# ---------------------------------------------------------------- 12. 分部建模与 SOTP（B20—B22）
SEG_SIGNALS = ["SOTP", "分部估值", "分部价值", "分业务建模", "分部经济特征", "分部预测表"]


def check_segment(doc, reg=None):
    joined = norm("\n".join(t for _, t in para_texts(doc))) + \
             norm("\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells))
    vm = None
    if reg:
        vm = ((reg.get("meta") or {}).get("valuation_method"))
    if not (any(s in joined for s in SEG_SIGNALS) or vm):
        return

    # B20：分部表（收入 + 毛利率 + ≥2 个业务行）
    ok = False
    for t in doc.tables:
        if not t.rows:
            continue
        head = norm(" ".join(c.text for c in t.rows[0].cells))
        if ("收入" in head) and ("毛利率" in head) and len(t.rows) >= 3:
            ok = True
            break
    if not ok:
        add("BLOCKER", "B20", "声明了分部/SOTP 估值，但未找到分部预测表（收入 + 毛利率 + 驱动）")

    # B21：EV 口径必须减净负债
    if ("EV" in joined or "企业价值" in joined) and ("净负债" not in joined and "有息负债" not in joined):
        add("BLOCKER", "B21", "使用 EV/企业价值口径但未减净负债（SOTP 常见错误 1：直接除以股本）")

    # B22：方法声明与"为何不用"
    if vm and vm not in joined:
        add("BLOCKER", "B22", f"registry 声明方法为 {vm}，正文未出现该方法的落地说明")
    if not any(k in joined for k in ["为何不用", "为何不采用", "不采用", "不选", "排除"]):
        add("WARN", "B22", "未见『为何不用其他方法』的说明（至少否掉一个候选方法）")


def check_registry_sotp(reg):
    """registry 内部勾稽：F10 收入合计 / F12 毛利率加权 / F13 分部价值加总"""
    if not reg:
        return
    meta = reg.get("meta") or {}
    segs = reg.get("segments") or []

    def val(d, k):
        v = (d.get(k) if isinstance(d, dict) else None)
        return float(v) if isinstance(v, (int, float)) else None

    rev_e = gm_e = None
    for k, v in (reg.get("vars") or {}).items():
        if not isinstance(v, dict):
            continue
        if k.upper().startswith("REV_26E"):
            rev_e = v.get("value")
        if k.upper().startswith("GM_26E"):
            gm_e = v.get("value")

    if segs:
        rev_sum = 0.0
        missing = False
        for s in segs:
            r = val(s.get("revenue") or {}, "2026E")
            if r is None:
                missing = True
                break
            rev_sum += r
        if not missing and rev_e and abs(rev_sum - rev_e) > 0.1:
            add("BLOCKER", "B21", f"分部收入合计 {rev_sum:.2f} ≠ 营业收入 {rev_e:.2f}（F10，容差 0.1 亿）")

        if not missing and gm_e and rev_sum:
            gp = 0.0
            for s in segs:
                r = val(s.get("revenue") or {}, "2026E") or 0
                g = val(s.get("gm") or {}, "2026E") or 0
                gp += r * g
            calc = gp / rev_sum
            if abs(calc - gm_e) * 100 > 0.5:
                add("BLOCKER", "B21",
                    f"分部毛利加权 {calc*100:.2f}% ≠ 综合毛利率 {gm_e*100:.2f}%（F12，容差 0.5pp）")

    sotp = reg.get("sotp") or {}
    total = val(sotp, "segments_total")
    vals = [v for v in (val(s, "value_2026E") for s in segs) if v is not None]
    if total and vals and abs(sum(vals) - total) > 0.5:
        add("BLOCKER", "B21", f"分部价值合计 {sum(vals):.1f} ≠ sotp.segments_total {total}（F13）")

    shares = val(meta.get("shares_total") or {}, "value")
    if total and shares:
        adj = (total + (val(sotp, "non_operating_assets") or 0)
               - (val(sotp, "net_debt") or 0) - (val(sotp, "minority_interest") or 0))
        mcap = adj * (1 - (val(sotp, "holding_discount") or 0))
        tp = mcap / shares
        mid = val(meta.get("target_price") or {}, "mid")
        if mid and abs(tp / mid - 1) > 0.02:
            add("BLOCKER", "B21", f"SOTP 加总目标价 {tp:.2f} 元与声明中枢 {mid} 偏差 >2%（F13）")
        elif mid:
            INFO.append({"code": "INFO",
                         "msg": f"SOTP 勾稽通过 → {tp:.2f} 元/股（中枢 {mid}）"})

    vm = meta.get("valuation_method")
    if segs and not vm:
        add("WARN", "B22", "registry 未声明 valuation_method（多分部公司须声明，B22）")
    if vm == "SOTP" and not meta.get("method_reason"):
        add("WARN", "B22", "声明 SOTP 但未写 method_reason（为何分部定价、为何不用合并倍数）")


# ---------------------------------------------------------------- 13. 版本指纹（B23）
def check_version(cover, reg=None):
    cut = _get(cover, "数据截止日")
    rep = _get(cover, "报告日期") or _get(cover, "报告日")
    if cut and rep:
        if rep < cut:
            add("BLOCKER", "B23", f"报告日期 {rep} 早于数据截止日 {cut}（版本倒置）")
    else:
        add("WARN", "B23", "封面缺『报告日期』或『数据截止日』，无法建立版本指纹（ch0 §12）")
    if not _get(cover, "版本"):
        add("WARN", "B23", "封面未标 registry 版本号（ch0 §12）")


# ---------------------------------------------------------------- 13b. 三表模型留痕（B28）
def check_model(reg, reg_path=None):
    """B28：公司深度/首次覆盖须有可核的三表模型（ch0 §5.4，《三表联动与 Shortcut 调用手册》§7）。

    判据（缺一即阻断）：
      1) registry.model 存在 → 否则 ch3 §3.2 的三表无从谈起；
      2) workbook 指向的文件真实存在；
      3) sheets 覆盖 PL / BS / CF；
      4) f9 三项（bs_balance / cash_to_bs / equity_roll）全为 true；
      5) review.reviewer 非空（有人对模型负责）；
      6) status == verified（built 只是半成品）。
    tool: manual 记 WARN（可交付但须说明并双人复核）。
    """
    if not reg:
        add("WARN", "B28", "未提供 --registry，无法校验三表模型留痕（ch0 §5.4）")
        return
    meta = reg.get("meta") or {}
    rtype = str(meta.get("report_type") or "")
    if "行业" in rtype:
        return  # 行业报告不强制个股三表

    model = reg.get("model")
    if not isinstance(model, dict) or not model:
        add("BLOCKER", "B28",
            "未登记三表模型（registry.model 缺失）：ch3 §3.2 要求三表由模型产出，"
            "跑 `python scripts/shortcut_model.py verify --workbook … --out model_block.yaml` 后粘入 registry",
            "只写『三表已联动、勾稽已通过』而无工作簿，视为未做（ch0 §5.4.4）")
        return

    tool = str(model.get("tool") or "")
    form = str(model.get("form") or "")
    if tool == "manual":
        add("WARN", "B28", "三表为手工建模（model.tool: manual，W09）：须在交付说明写明原因，并双人复核")

    # 1) 工作簿可读
    wb = model.get("workbook")
    if not wb:
        add("BLOCKER", "B28", "model.workbook 缺失：模型无实体，B28 不成立")
    else:
        base = os.path.dirname(os.path.abspath(reg_path)) if reg_path else os.getcwd()
        path = wb if os.path.isabs(wb) else os.path.join(base, wb)
        if not os.path.exists(path):
            add("BLOCKER", "B28", f"model.workbook 不存在：{wb}（相对 registry 解析为 {path}）")
        else:
            _check_model_file(path, model)

    # 2) 三表齐备
    sheets = model.get("sheets") or []
    if not isinstance(sheets, (list, tuple)):
        sheets = [str(sheets)]
    up = " ".join(str(s).upper() for s in sheets)
    miss = [k for k, alts in (("PL", ("PL", "利润", "损益")),
                              ("BS", ("BS", "资产")),
                              ("CF", ("CF", "现金"))) if not any(a in up for a in alts)]
    if miss:
        add("BLOCKER", "B28", f"model.sheets 未覆盖三表：缺 {', '.join(miss)}（应为 Assumptions/PL/BS/CF/Checks）")

    # 3) F9 三项
    f9 = model.get("f9")
    if not isinstance(f9, dict) or not f9:
        add("BLOCKER", "B28", "model.f9 缺失：三表勾稽未留痕（F9）")
    else:
        bad = [k for k in ("bs_balance", "cash_to_bs", "equity_roll") if not bool(f9.get(k))]
        if bad:
            add("BLOCKER", "B28", f"F9 勾稽未通过：{', '.join(bad)} 为 false"
                                  f"（未评估不等于通过，见手册 §6.1）")

    # 4) 复核人
    rv = (model.get("review") or {}).get("reviewer") if isinstance(model.get("review"), dict) else None
    if not rv:
        add("BLOCKER", "B28", "model.review.reviewer 为空：模型无人负责，不得引用")

    # 5) 状态
    if str(model.get("status") or "").lower() != "verified":
        add("BLOCKER", "B28",
            f"model.status = {model.get('status')!r}（须为 verified）：built 状态视为半成品")

    # 6) 可复现性
    if not model.get("prompt_ref"):
        add("WARN", "B28", "model.prompt_ref 缺失：模型不可复现（建议保留 plan 生成的 prompt）")
    if not model.get("session") and form == "cli":
        add("WARN", "B28", "model.session 为空：CLI 会话无法续接，迭代修改只能重建")


def _check_model_file(path, model):
    """用 openpyxl 交叉核对工作簿实体（只在库可用时做，避免硬依赖）。"""
    try:
        import openpyxl
    except Exception:
        add("WARN", "B28", "未安装 openpyxl，跳过工作簿实体核对")
        return
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    except Exception as e:
        add("BLOCKER", "B28", f"model.workbook 无法打开：{e}")
        return
    try:
        titles = [t.upper() for t in wb.sheetnames]
        for k, alts in (("PL", ("PL", "利润", "损益")), ("BS", ("BS", "资产")), ("CF", ("CF", "现金"))):
            if not any(a in " ".join(titles) for a in alts):
                add("BLOCKER", "B28", f"工作簿实体缺 {k} 表（工作表：{', '.join(wb.sheetnames[:6])}）")
        if not any("CHECK" in t or "勾稽" in t for t in titles):
            add("WARN", "B28", "工作簿无 Checks/勾稽页：勾稽结果未在表内留痕（手册 §4 第③段）")
    finally:
        try:
            wb.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 14. 一键溯源（B24/B25）
def check_traceability(doc, sources_path):
    """B24 台账完整性；B25 跳转闭环（角标→索引→原文/回跳，零死链）。"""
    if not sources_path:
        add("WARN", "B24", "未提供 --sources 台账，无法校验一键溯源（ch0 §5.3）")
        return
    try:
        from traceability import load_sources, audit as trace_audit
    except ImportError as e:
        add("WARN", "B24", f"未加载 traceability 模块：{e}")
        return
    try:
        src = load_sources(sources_path)
    except Exception as e:
        add("WARN", "B24", f"sources 读取失败：{e}")
        return
    blockers, warns, stats = trace_audit(doc, src)
    for b in blockers:
        code = "B24" if ("台账" in b or "无该条目" in b or "缺字段" in b) else "B25"
        add("BLOCKER", code, b)
    for w in warns:
        add("WARN", "B25", w)
    if not blockers and not warns:
        INFO.append({"code": "INFO",
                     "msg": f"一键溯源通过：{stats['cited']} 类角标 / "
                            f"{stats['quotes']} 条原文摘录 / 锚点书签配对完整"})


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="研报交付门禁校验器")
    ap.add_argument("docx")
    ap.add_argument("--registry", default=None)
    ap.add_argument("--strict", action="store_true", help="WARN 也视为不通过")
    ap.add_argument("--sources", default=None, help="溯源台账 sources.yaml（一键溯源校验）")
    ap.add_argument("--min-figs", type=int, default=6,
                    help="图表数量下限（深度报告 6 / 首次覆盖 5 / 行业 4）")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    if not os.path.exists(args.docx):
        print(f"[FATAL] 文件不存在：{args.docx}")
        return 2

    doc = Document(args.docx)
    cover = parse_cover(doc)
    cutoff = _get(cover, "数据截止日") or None

    check_citations(doc)
    check_placeholders(doc)
    check_figure_numbering(doc)
    check_dirty(doc)
    check_time(doc, cutoff)
    check_rating(cover)
    check_probability(doc, cover)
    check_table_math(doc)
    check_structure(doc)
    reg = None
    if args.registry:
        reg = check_registry(doc, args.registry)
        check_registry_sotp(reg)
    check_figure_quota(doc, args.min_figs)
    check_attribution(doc)
    check_segment(doc, reg)
    check_version(cover)
    check_model(reg, args.registry)
    check_traceability(doc, args.sources)

    print("=" * 72)
    print(f"报告：{os.path.basename(args.docx)}")
    print(f"封面解析：{ {k: v for k, v in cover.items() if k} }")
    print("=" * 72)

    if BLOCK:
        print(f"\n[BLOCKER] {len(BLOCK)} 项 —— 不得作为可对外稿交付\n")
        for b in BLOCK:
            print(f"  ✗ {b['code']} {b['msg']}")
            if b.get("detail"):
                print(f"        → {b['detail']}")
    if WARN:
        print(f"\n[WARN] {len(WARN)} 项 —— 须在交付说明中逐条解释\n")
        for w in WARN:
            print(f"  ! {w['code']} {w['msg']}")
            if w.get("detail"):
                print(f"        → {w['detail']}")
    if not BLOCK and not WARN:
        print("\n[PASS] 全项通过")

    print("\n" + "-" * 72)
    print(f"结论：BLOCKER {len(BLOCK)} / WARN {len(WARN)} → "
          f"{'不可交付（DRAFT）' if BLOCK else '可通过'}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"blocker": BLOCK, "warn": WARN, "cover": cover}, f, ensure_ascii=False, indent=2)

    if BLOCK:
        return 1
    if WARN and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
