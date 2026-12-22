# -*- coding: utf-8 -*-
"""charts.py —— 研报图表统一渲染器（v2.3）

设计原则
1) 图型由"数据形态"决定，不由作者喜好决定（见《版式与排版规范》§4.3 强制矩阵）。
2) 一次调用产出 300dpi PNG，尺寸按版心 14.5cm 对齐，插入 Word 不再缩放失真。
3) A 股配色约定：正增长/正向贡献用红，负增长/负向用绿（与 K 线一致）。
4) 每张图必须能被门禁"读懂"：图题里写明图型关键词，否则 B27 阻断。

对外只暴露 render(kind, out_path, **spec)。
kind 取值：combo / bar / grouped_bar / stacked_bar / donut / waterfall /
           heatmap / scatter / sparkline
"""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Rectangle

# ---------------------------------------------------------------- 视觉常量
CN_FONT = "SimHei"
INK = "#1A1A1A"
AXIS = "#BFBFBF"
GRID = "#D9D9D9"
NAVY = "#1F3864"
BLUE = "#2E75B6"
LBLUE = "#9DC3E6"
RED = "#C00000"
GREEN = "#2E8B57"
ORANGE = "#ED7D31"
GRAY = "#7F7F7F"
PALETTE = [NAVY, BLUE, LBLUE, ORANGE, GRAY, RED, GREEN]

DPI = 300
W_IN = 14.5 / 2.54          # 版心宽度（英寸）
H_IN = 6.2 / 2.54           # 默认图高（英寸）


def _setup():
    plt.rcParams.update({
        "font.sans-serif": [CN_FONT, "Microsoft YaHei", "SimSun"],
        "font.family": "sans-serif",
        "axes.unicode_minus": False,
        "font.size": 7.5,
        "axes.edgecolor": AXIS,
        "axes.linewidth": 0.6,
        "axes.labelcolor": INK,
        "axes.labelsize": 7.5,
        "xtick.color": "#404040",
        "ytick.color": "#404040",
        "xtick.labelsize": 7,
        "ytick.labelsize": 7,
        "legend.fontsize": 7,
        "legend.frameon": False,
        "figure.dpi": DPI,
        "savefig.dpi": DPI,
    })


def _clean(ax, axis="y"):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.grid(axis=axis, color=GRID, lw=0.5, ls=(0, (3, 2)), alpha=0.9)
    ax.set_axisbelow(True)


def _fmt_neg(s):
    return s.replace("-", "−")


def _save(fig, out):
    d = os.path.dirname(os.path.abspath(out))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    fig.savefig(out, bbox_inches="tight", pad_inches=0.04,
                facecolor="white", dpi=DPI)
    plt.close(fig)
    return out


# ---------------------------------------------------------------- 各类图型
def _combo(out, x=None, bars=None, lines=None, ylabel="", y2label="",
           bar_colors=None, label_bars=True, label_fmt="{:.1f}",
           ylim=None, y2lim=None, figsize=None):
    """柱 + 线双轴：最常用于「营收柱 + 增速线」「分部收入柱 + 毛利率线」。"""
    fig, ax = plt.subplots(figsize=figsize or (W_IN, H_IN))
    idx = np.arange(len(x))
    bars = bars or []
    lines = lines or []
    n = max(len(bars), 1)
    w = 0.62 / n if n > 1 else 0.55
    for i, b in enumerate(bars):
        off = (i - (n - 1) / 2) * w
        vals = b["values"]
        cols = b.get("colors") or (bar_colors or [NAVY] * len(vals))
        ax.bar(idx + off, vals, w, label=b["name"], color=cols,
               edgecolor="white", linewidth=0.4, zorder=3)
        if label_bars:
            for xi, v in zip(idx + off, vals):
                ax.annotate(label_fmt.format(v), (xi, v), ha="center",
                            va="bottom" if v >= 0 else "top",
                            fontsize=6.4, color="#404040",
                            xytext=(0, 2 if v >= 0 else -2),
                            textcoords="offset points")
    ax.set_xticks(idx, x)
    ax.set_ylabel(ylabel)
    _clean(ax)
    if ylim:
        ax.set_ylim(*ylim)
    ax2 = None
    if lines:
        ax2 = ax.twinx()
        for j, ln in enumerate(lines):
            c = ln.get("color") or PALETTE[(j + 1) % len(PALETTE)]
            ax2.plot(idx, ln["values"], marker=ln.get("marker", "o"),
                     ms=3.6, lw=1.3, color=c, label=ln["name"], zorder=5,
                     ls=ln.get("ls", "-"))
            if ln.get("label", True):
                vals = list(ln["values"])
                last = len(idx) - 1
                for xi, v in zip(idx, vals):
                    prev = vals[xi - 1] if xi > 0 else None
                    nxt = vals[xi + 1] if xi < last else None
                    if xi == last:
                        xy, ha, va = (-9, -7), "right", "top"      # 末点：左下，避开柱顶标签
                    elif xi == 0:
                        xy, ha, va = (0, 9), "center", "bottom"    # 首点：上方，避开横轴刻度
                    elif (prev is None or v <= prev) and (nxt is None or v <= nxt):
                        xy, ha, va = (0, -9), "center", "top"
                    elif (prev is None or v >= prev) and (nxt is None or v >= nxt):
                        xy, ha, va = (0, 9), "center", "bottom"
                    else:
                        xy, ha, va = (8, 0), "left", "center"
                    ax2.annotate(ln.get("fmt", "{:.1f}").format(v), (xi, v),
                                 ha=ha, va=va, fontsize=6.2, color=c,
                                 xytext=xy, textcoords="offset points", zorder=6,
                                 bbox=dict(facecolor="white", edgecolor="none",
                                           pad=0.6, alpha=0.9))
        ax2.set_ylabel(y2label or lines[0]["name"])
        ax2.spines["top"].set_visible(False)
        if y2lim:
            ax2.set_ylim(*y2lim)
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, loc="lower left",
                  bbox_to_anchor=(0.0, 1.01), ncol=len(l1 + l2), borderaxespad=0.2)
    elif len(bars) > 1:
        ax.legend(loc="lower left", bbox_to_anchor=(0.0, 1.01), ncol=len(bars),
                  borderaxespad=0.2)
    return _save(fig, out)


def _bar(out, x=None, values=None, ylabel="", colors=None, hline=None,
         hline_label="", label_fmt="{:.1f}", horizontal=False,
         figsize=None, ylim=None, annotate=True):
    """单序列柱状：可比公司对比、情景目标价、评级档位。"""
    fig, ax = plt.subplots(figsize=figsize or (W_IN, H_IN * 0.92))
    idx = np.arange(len(x))
    if colors is None:
        colors = [RED if v >= 0 else GREEN for v in values]
    if horizontal:
        ax.barh(idx, values, 0.6, color=colors, edgecolor="white",
                linewidth=0.4, zorder=3)
        ax.set_yticks(idx, x)
        ax.invert_yaxis()
        _clean(ax, "x")
        ax.set_xlabel(ylabel)
        if annotate:
            for yi, v in zip(idx, values):
                ax.annotate(label_fmt.format(v), (v, yi), va="center",
                            ha="left" if v >= 0 else "right", fontsize=6.6,
                            color="#404040", xytext=(3 if v >= 0 else -3, 0),
                            textcoords="offset points")
        if hline is not None:
            ax.axvline(hline, color=ORANGE, lw=1, ls="--", zorder=4)
            ax.annotate(hline_label, (hline, idx[-1] + 0.45), color=ORANGE,
                        fontsize=6.6, ha="left", va="bottom")
    else:
        ax.bar(idx, values, 0.58, color=colors, edgecolor="white",
               linewidth=0.4, zorder=3)
        ax.set_xticks(idx, x)
        ax.set_ylabel(ylabel)
        _clean(ax)
        if ylim:
            ax.set_ylim(*ylim)
        if annotate:
            for xi, v in zip(idx, values):
                ax.annotate(label_fmt.format(v), (xi, v), ha="center",
                            va="bottom" if v >= 0 else "top", fontsize=6.6,
                            color="#404040",
                            xytext=(0, 2 if v >= 0 else -2),
                            textcoords="offset points")
        if hline is not None:
            ax.axhline(hline, color=ORANGE, lw=1, ls="--", zorder=4)
            ax.annotate(hline_label, (len(x) - 0.55, hline), color=ORANGE,
                        fontsize=6.6, ha="right", va="bottom", zorder=6,
                        bbox=dict(facecolor="white", edgecolor="none",
                                  pad=0.6, alpha=0.9))
    return _save(fig, out)


def _grouped_bar(out, x=None, groups=None, ylabel="", figsize=None,
                 label_fmt="{:.1f}"):
    """分组柱：同一口径下多主体对比（如本公司 vs 可比公司的 PS 与 PE）。"""
    fig, ax = plt.subplots(figsize=figsize or (W_IN, H_IN * 0.92))
    idx = np.arange(len(x))
    n = max(len(groups or []), 1)
    w = 0.7 / n
    for i, g in enumerate(groups or []):
        off = (i - (n - 1) / 2) * w
        ax.bar(idx + off, g["values"], w, label=g["name"],
               color=g.get("color") or PALETTE[i % len(PALETTE)],
               edgecolor="white", linewidth=0.4, zorder=3)
        for xi, v in zip(idx + off, g["values"]):
            ax.annotate(label_fmt.format(v) if v is not None else "—",
                        (xi, v), ha="center", va="bottom", fontsize=6.2,
                        color="#404040", xytext=(0, 2),
                        textcoords="offset points")
    ax.set_xticks(idx, x)
    ax.set_ylabel(ylabel)
    _clean(ax)
    ax.legend(loc="upper left", ncol=n)
    return _save(fig, out)


def _stacked_bar(out, x=None, series=None, ylabel="", figsize=None,
                 label_fmt="{:.1f}"):
    """堆叠柱：结构随时间变化（分部收入占比演进）。"""
    fig, ax = plt.subplots(figsize=figsize or (W_IN, H_IN * 0.92))
    idx = np.arange(len(x))
    bottom = np.zeros(len(x))
    for i, s in enumerate(series or []):
        v = np.array(s["values"], dtype=float)
        ax.bar(idx, v, 0.58, bottom=bottom, label=s["name"],
               color=s.get("color") or PALETTE[i % len(PALETTE)],
               edgecolor="white", linewidth=0.5, zorder=3)
        for xi, vi, bi in zip(idx, v, bottom):
            if vi > 0:
                ax.annotate(label_fmt.format(vi), (xi, bi + vi / 2),
                            ha="center", va="center", fontsize=6.4,
                            color="white")
        bottom += v
    ax.set_xticks(idx, x)
    ax.set_ylabel(ylabel)
    _clean(ax)
    ax.legend(loc="upper left", ncol=len(series or []))
    return _save(fig, out)


def _donut(out, labels=None, values=None, center="", figsize=None,
           colors=None, label_fmt="{:.1f}%"):
    """环形/饼图：结构占比。占比由数值自动归一，避免"占比之和≠100%"。"""
    fig, ax = plt.subplots(figsize=figsize or (W_IN, 5.6 / 2.54))
    vals = np.array(values, dtype=float)
    total = vals.sum()
    cols = colors or PALETTE[:len(vals)]
    wedge_kw = dict(startangle=90, counterclock=False)
    ax.pie(vals, colors=cols, wedgeprops=dict(width=0.42,
                                              edgecolor="white", linewidth=1.2),
           **wedge_kw)
    # 引线标注：名称 + 占比
    for i, (lab, v) in enumerate(zip(labels, vals)):
        ang = 90 - 360 * (np.cumsum(vals)[i] - v / 2) / total
        rad = np.deg2rad(ang)
        x0, y0 = 0.5 * np.cos(rad), 0.5 * np.sin(rad)
        x1, y1 = 1.18 * np.cos(rad), 1.18 * np.sin(rad)
        ax.annotate(f"{lab} {label_fmt.format(v / total * 100)}",
                    xy=(x0, y0), xytext=(x1, y1), fontsize=7, color=INK,
                    ha="left" if x1 >= 0 else "right", va="center",
                    arrowprops=dict(arrowstyle="-", color="#BFBFBF", lw=0.6,
                                    shrinkA=0, shrinkB=0))
    if center:
        ax.text(0, 0, center, ha="center", va="center", fontsize=8,
                color=INK, linespacing=1.4)
    ax.set_aspect("equal")
    ax.set_xlim(-1.5, 1.5)
    ax.set_ylim(-1.25, 1.25)
    return _save(fig, out)


def _waterfall(out, labels=None, values=None, total_label="合计",
               ylabel="", figsize=None, unit_fmt="{:.1f}"):
    """瀑布图：SOTP 分部价值加总、利润归因拆解。
    values 依次累加；最后一项由 total=True 标记为合计柱（可省略，自动追加）。"""
    fig, ax = plt.subplots(figsize=figsize or (W_IN, H_IN))
    xs, cum = [], 0.0
    base = []
    heights = []
    cols = []
    names = list(labels)
    vs = list(values)
    for v in vs:
        base.append(cum if v >= 0 else cum + v)
        heights.append(abs(v))
        cols.append(BLUE if v >= 0 else GREEN)
        cum += v
    base.append(0)
    heights.append(cum)
    cols.append(NAVY)
    names.append(total_label)
    xs = np.arange(len(names))
    ax.bar(xs, heights, 0.56, bottom=base, color=cols, edgecolor="white",
           linewidth=0.5, zorder=3)
    # 连线与数值
    prev = 0.0
    for i, v in enumerate(vs):
        top = prev + v
        ax.plot([i + 0.28, i + 0.72], [top, top], color="#A6A6A6", lw=0.7,
                ls=(0, (2, 1.5)), zorder=2)
        ax.annotate(unit_fmt.format(v), (i, top), ha="center", va="bottom",
                    fontsize=6.6, color=INK, xytext=(0, 3),
                    textcoords="offset points")
        prev = top
    ax.annotate(unit_fmt.format(cum), (len(names) - 1, cum), ha="center",
                va="bottom", fontsize=7, color=NAVY, fontweight="bold",
                xytext=(0, 3), textcoords="offset points")
    ax.set_xticks(xs, names)
    ax.set_ylabel(ylabel)
    _clean(ax)
    ax.set_ylim(0, max(heights) * 1.18)
    return _save(fig, out)


def _heatmap(out, rows=None, cols=None, matrix=None, cbar_label="",
             fmt="{:.1f}", cmap="RdYlBu_r", figsize=None, center=None):
    """热力图：敏感性矩阵（软件 PS × 硬件 PS → 目标价）。"""
    fig, ax = plt.subplots(figsize=figsize or (W_IN * 0.82, H_IN * 0.95))
    m = np.array(matrix, dtype=float)
    im = ax.imshow(m, cmap=cmap, aspect="auto",
                   vmin=center[0] if center else None,
                   vmax=center[1] if center else None)
    ax.set_xticks(np.arange(len(cols)), cols)
    ax.set_yticks(np.arange(len(rows)), rows)
    ax.set_xlabel("硬件 PS（倍）")
    ax.set_ylabel("软件 PS（倍）")
    for i in range(m.shape[0]):
        for j in range(m.shape[1]):
            v = m[i, j]
            mid = (m.min() + m.max()) / 2
            ax.text(j, i, fmt.format(v), ha="center", va="center",
                    fontsize=7.2, color="white" if abs(v - mid) > (m.max() - m.min()) * 0.32 else INK)
    ax.set_xticks(np.arange(-.5, len(cols), 1), minor=True)
    ax.set_yticks(np.arange(-.5, len(rows), 1), minor=True)
    ax.grid(which="minor", color="white", lw=1.0)
    ax.tick_params(which="minor", length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.036, pad=0.02)
    cb.set_label(cbar_label, fontsize=7)
    cb.ax.tick_params(labelsize=6.5)
    cb.outline.set_visible(False)
    return _save(fig, out)


def _bands(out, labels=None, spans=None, ranges=None, colors=None, xlabel="",
           marker=None, marker_label="", figsize=None):
    """档位区间条：把评级档位画成"区间"而非"中点柱"。
    类别名放左侧轴外，区间文字放条端外侧，标记线单独占顶部一行，避免互相压字。"""
    n = len(labels)
    fig, ax = plt.subplots(figsize=figsize or (W_IN, 5.6 / 2.54))
    for i, (lo, hi) in enumerate(spans):
        ax.barh(i, hi - lo, left=lo, height=0.5,
                color=(colors or [])[i] if colors else PALETTE[i],
                edgecolor="white", linewidth=0.6, zorder=3)
        txt = (ranges or [])[i] if ranges else f"{lo:g}~{hi:g}%"
        if i == 0:
            ax.text(lo - 1.2, i, txt, ha="right", va="center",
                    fontsize=6.6, color=INK)
        else:
            ax.text(hi + 1.2, i, txt, ha="left", va="center",
                    fontsize=6.6, color=INK)
    if marker is not None:
        ax.axvline(marker, color=ORANGE, lw=1.1, ls="--", zorder=5)
        ax.text(marker + 1.0, -0.72, marker_label, color=ORANGE, fontsize=6.8,
                ha="left", va="center")
    ax.set_yticks(range(n), labels)
    ax.tick_params(axis="y", length=0)
    ax.set_xlabel(xlabel)
    lo_all = min([sp[0] for sp in spans] + ([marker] if marker is not None else []))
    hi_all = max([sp[1] for sp in spans] + [0])
    ax.set_xlim(lo_all - 8, hi_all + 14)
    ax.set_ylim(n - 0.45, -1.05)      # 顶部留一行给标记线文字
    _clean(ax, "x")
    return _save(fig, out)


def _scatter(out, x=None, y=None, labels=None, xlabel="", ylabel="",
             figsize=None, hline=None, hline_label="", fit=True):
    """散点：可比公司分布（PS vs 增速），用于说明"贵得没有理由"。"""
    fig, ax = plt.subplots(figsize=figsize or (W_IN * 0.86, H_IN))
    ax.scatter(x, y, s=26, color=BLUE, edgecolor="white", linewidth=0.6,
               zorder=3)
    for xi, yi, lab in zip(x, y, labels or [""] * len(x)):
        ax.annotate(lab, (xi, yi), fontsize=6.6, color=INK,
                    xytext=(4, 4), textcoords="offset points")
    if fit and len(x) > 2:
        k, b = np.polyfit(x, y, 1)
        xs = np.linspace(min(x), max(x), 20)
        ax.plot(xs, k * xs + b, color=GRAY, lw=0.9, ls="--", zorder=2)
    if hline is not None:
        ax.axhline(hline, color=ORANGE, lw=1, ls="--")
        ax.annotate(hline_label, (min(x), hline), color=ORANGE, fontsize=6.6,
                    va="bottom")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    _clean(ax, "both")
    return _save(fig, out)


def _sparkline(out, values=None, color=None, width_cm=2.6, height_cm=0.55):
    """迷你图（sparkline）：嵌入表格单元格的趋势线，无坐标轴、无标签。"""
    vals = np.array(values, dtype=float)
    w, h = width_cm / 2.54, height_cm / 2.54
    fig = plt.figure(figsize=(w, h), dpi=DPI)
    ax = fig.add_axes([0, 0, 1, 1])
    c = color or (RED if vals[-1] >= vals[0] else GREEN)
    ax.plot(np.arange(len(vals)), vals, color=c, lw=1.0,
            solid_capstyle="round")
    ax.fill_between(np.arange(len(vals)), vals, vals.min(), color=c, alpha=0.12)
    ax.plot([len(vals) - 1], [vals[-1]], "o", ms=2.4, color=c)
    ax.set_ylim(vals.min() - abs(vals).max() * 0.15,
                vals.max() + abs(vals).max() * 0.15)
    ax.axis("off")
    fig.savefig(out, transparent=True, bbox_inches="tight", pad_inches=0)
    plt.close(fig)
    return out


_KINDS = {
    "combo": _combo, "bar": _bar, "grouped_bar": _grouped_bar,
    "stacked_bar": _stacked_bar, "donut": _donut, "waterfall": _waterfall,
    "heatmap": _heatmap, "scatter": _scatter, "sparkline": _sparkline,
    "bands": _bands,
}


def _ascii_minus(o):
    """SimHei 无 U+2212（真减号）字形：统一换成 ASCII 连字符，避免方块字。"""
    if isinstance(o, str):
        return o.replace("\u2212", "-")
    if isinstance(o, list):
        return [_ascii_minus(x) for x in o]
    if isinstance(o, tuple):
        return tuple(_ascii_minus(x) for x in o)
    if isinstance(o, dict):
        return {k: _ascii_minus(v) for k, v in o.items()}
    return o


def render(kind, out_path, **spec):
    """统一入口：render("combo", "out.png", x=[...], bars=[...], lines=[...])"""
    if kind not in _KINDS:
        raise ValueError(f"未支持图型：{kind}（可选 {sorted(_KINDS)}）")
    _setup()
    spec = _ascii_minus(spec)
    return _KINDS[kind](out_path, **spec)


if __name__ == "__main__":
    # 自检：九种图型一次全出，避免到写报告时才发现字体/接口问题
    import sys
    outdir = sys.argv[1] if len(sys.argv) > 1 else "_charts_selftest"
    os.makedirs(outdir, exist_ok=True)
    render("combo", f"{outdir}/combo.png", x=["2025A", "2026E", "2027E", "2028E"],
           bars=[{"name": "营业收入", "values": [31.71, 35.0, 41.0, 47.5]}],
           lines=[{"name": "归母净利", "values": [0.64, 1.30, 1.85, 2.45], "color": RED}],
           ylabel="营业收入（亿元）", y2label="归母净利（亿元）")
    render("bar", f"{outdir}/bar.png", x=["拓维", "曙光", "高新", "神码"],
           values=[12.8, 8.2, 3.67, 0.16], ylabel="PS（倍）")
    render("grouped_bar", f"{outdir}/grouped.png", x=["2025A", "2026E"],
           groups=[{"name": "PS", "values": [11.6, 12.8]},
                   {"name": "PB", "values": [9.1, 8.7]}], ylabel="倍")
    render("stacked_bar", f"{outdir}/stacked.png", x=["2025A", "2026E"],
           series=[{"name": "软件", "values": [21.31, 25.0]},
                   {"name": "硬件", "values": [8.49, 8.5]}], ylabel="亿元")
    render("donut", f"{outdir}/donut.png", labels=["软件", "硬件", "鸿蒙"],
           values=[25.0, 8.5, 1.5], center="2026E\n35.0 亿元")
    render("waterfall", f"{outdir}/waterfall.png", labels=["软件", "硬件", "鸿蒙"],
           values=[112.5, 8.5, 12.0], total_label="合计", ylabel="亿元")
    render("heatmap", f"{outdir}/heatmap.png", rows=["3.0", "4.5", "6.0"],
           cols=["0.8", "1.0", "1.5"],
           matrix=[[7.4, 7.6, 7.9], [10.4, 10.5, 10.9], [13.4, 13.5, 13.9]],
           cbar_label="目标价（元）")
    render("scatter", f"{outdir}/scatter.png", x=[0.16, 3.67, 8.2, 12.8],
           y=[28, 22, 34, 3.7], labels=["神码", "高新", "曙光", "拓维"],
           xlabel="PS（倍）", ylabel="2026E 净利增速（%）")
    render("sparkline", f"{outdir}/spark.png", values=[31.7, 35.0, 41.0, 47.5])
    print(f"[OK] 图表自检完成 → {outdir}/")
