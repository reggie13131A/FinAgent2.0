# -*- coding: utf-8 -*-
"""
券商研报图表生成脚本（通用工具）
生成：折线图(趋势)、柱状图(直方图)、分组柱状图、饼图、sparkline(迷你趋势图)、
      双轴图、情景概率加权图，统一使用中文字体 + 研报简洁风格。
输出 PNG 图片，供嵌入 Word。

用法示例：
  python make_charts.py line   --out trend.png ...
  python make_charts.py bar    --out mix.png ...
  python make_charts.py pie    --out pie.png ...
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
import argparse
import json

# 中文字体
for _name in ["Microsoft YaHei", "SimHei", "PingFang SC", "Noto Sans CJK SC"]:
    if any(f.name == _name for f in fm.fontManager.ttflist):
        plt.rcParams["font.sans-serif"] = [_name, "SimHei", "DejaVu Sans"]
        break
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.dpi"] = 150

# 研报配色（简洁、专业）
C_MAIN = "#1f5fa8"      # 主色 蓝
C_ACCENT = "#c0392b"    # 强调 红（中国语境：上涨/正向）
C_GREEN = "#2e8b57"     # 绿（下跌/负向）
C_GRAY = "#8c8c8c"
C_SERIES = ["#1f5fa8", "#c0392b", "#2e8b57", "#e67e22", "#8e44ad", "#16a085", "#d35400", "#7f8c8d"]


def _parse_series(spec):
    """解析 '标签=数值,数值,...' 或 '标签=数值' 列表 -> (labels, values)"""
    labels, values = [], []
    for item in spec.split("|"):
        item = item.strip()
        if not item:
            continue
        if "=" in item:
            lab, val = item.split("=", 1)
        else:
            lab, val = "", item
        labels.append(lab.strip())
        # 支持逗号分隔的数值序列（用于折线多组）
        vals = [v.strip() for v in val.split(",")]
        values.append([float(v) for v in vals if v not in ("", "-")])
    return labels, values


def _style(ax, title, ylabel, xlabel="", source=""):
    ax.set_title(title, fontsize=13, fontweight="bold", pad=12, loc="left")
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=10)
    if xlabel:
        ax.set_xlabel(xlabel, fontsize=10)
    ax.grid(axis="y", linestyle="--", alpha=0.35)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    if source:
        ax.text(0, -0.16, source, transform=ax.transAxes,
                fontsize=8, color=C_GRAY, ha="left")


def line(args):
    """折线图：多期趋势。--series '营收=31.54,41.07,31.71|归母净利=0.45,-1.01,0.64' --x 2023,2024,2025"""
    labels, values = _parse_series(args.series)
    x = args.x.split(",") if args.x else [str(i + 1) for i in range(len(values[0]))]
    fig, ax = plt.subplots(figsize=(args.w, args.h))
    for i, vals in enumerate(values):
        ax.plot(x, vals, marker="o", linewidth=2, color=C_SERIES[i % len(C_SERIES)],
                label=labels[i] if labels[i] else f"系列{i+1}")
    _style(ax, args.title, args.ylabel, args.xlabel, args.source)
    ax.legend(fontsize=9, frameon=False)
    fig.tight_layout()
    fig.savefig(args.out, bbox_inches="tight", facecolor="white")
    print("saved", args.out)


def bar(args):
    """柱状图/直方图。--series '硬件=1.90|软件=11.21'"""
    labels, values = _parse_series(args.series)
    vals = [v[0] for v in values]
    fig, ax = plt.subplots(figsize=(args.w, args.h))
    bars = ax.bar(labels, vals, color=C_SERIES[:len(labels)], width=0.55)
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v, f"{v:g}", ha="center",
                va="bottom" if v >= 0 else "top", fontsize=9)
    _style(ax, args.title, args.ylabel, args.xlabel, args.source)
    fig.tight_layout()
    fig.savefig(args.out, bbox_inches="tight", facecolor="white")
    print("saved", args.out)


def grouped_bar(args):
    """分组柱状图：多年多指标对比。--series '营收=31.54,41.07,31.71|归母=0.45,-1.01,0.64' --groups 2023,2024,2025"""
    labels, values = _parse_series(args.series)
    groups = args.groups.split(",") if args.groups else [str(i + 1) for i in range(len(values[0]))]
    import numpy as np
    n = len(groups)
    width = 0.8 / len(values)
    x = np.arange(n)
    fig, ax = plt.subplots(figsize=(args.w, args.h))
    for i, vals in enumerate(values):
        ax.bar(x + i * width, vals, width, label=labels[i] if labels[i] else f"系列{i+1}",
               color=C_SERIES[i % len(C_SERIES)])
    ax.set_xticks(x + width * (len(values) - 1) / 2)
    ax.set_xticklabels(groups)
    _style(ax, args.title, args.ylabel, args.xlabel, args.source)
    ax.legend(fontsize=9, frameon=False)
    fig.tight_layout()
    fig.savefig(args.out, bbox_inches="tight", facecolor="white")
    print("saved", args.out)


def pie(args):
    """饼图：占比。--series '软件=85.5|硬件=14.5'"""
    labels, values = _parse_series(args.series)
    vals = [v[0] for v in values]
    fig, ax = plt.subplots(figsize=(args.w, args.h))
    ax.pie(vals, labels=labels, autopct="%1.1f%%", colors=C_SERIES[:len(labels)],
           startangle=90, counterclock=False, textprops={"fontsize": 10})
    _style(ax, args.title, "", "", args.source)
    fig.tight_layout()
    fig.savefig(args.out, bbox_inches="tight", facecolor="white")
    print("saved", args.out)


def sparkline(args):
    """迷你趋势图（表格内嵌）。--series '31.54,41.07,31.71'"""
    _, values = _parse_series(args.series)
    vals = values[0]
    x = list(range(len(vals)))
    fig, ax = plt.subplots(figsize=(args.w, args.h))
    ax.plot(x, vals, color=args.color or C_MAIN, linewidth=1.5)
    ax.fill_between(x, vals, alpha=0.15, color=args.color or C_MAIN)
    ax.axis("off")
    fig.tight_layout(pad=0.1)
    fig.savefig(args.out, bbox_inches="tight", facecolor="white", transparent=True)
    print("saved", args.out)


def dual_axis(args):
    """双轴图：营收(柱) + 同比增速(折线)。--series '营收=31.54,41.07,31.71' --right '同比=-22.79,29.7,-22.8' --x 2023,2024,2025"""
    labels, values = _parse_series(args.series)
    rlabs, rvals = _parse_series(args.right)
    x = args.x.split(",") if args.x else [str(i + 1) for i in range(len(values[0]))]
    fig, ax = plt.subplots(figsize=(args.w, args.h))
    ax.bar(x, values[0], color=C_MAIN, width=0.5, label=labels[0] or "左轴")
    ax.set_ylabel(args.ylabel, fontsize=10)
    ax2 = ax.twinx()
    ax2.plot(x, rvals[0], marker="o", color=C_ACCENT, linewidth=2, label=rlabs[0] or "右轴")
    ax2.set_ylabel(args.rylabel, fontsize=10)
    ax2.axhline(0, color=C_GRAY, linewidth=0.8, linestyle="--")
    ax.set_title(args.title, fontsize=13, fontweight="bold", pad=12, loc="left")
    ax.grid(axis="y", linestyle="--", alpha=0.35)
    ax.spines["top"].set_visible(False)
    ax2.spines["top"].set_visible(False)
    if args.source:
        ax.text(0, -0.16, args.source, transform=ax.transAxes, fontsize=8, color=C_GRAY, ha="left")
    fig.tight_layout()
    fig.savefig(args.out, bbox_inches="tight", facecolor="white")
    print("saved", args.out)


def scenario(args):
    """情景概率加权：条形 + 加权值标注。--series '悲观=18,0.4|中性=26,0.4|乐观=34,0.2'"""
    labels, values = _parse_series(args.series)
    fig, ax = plt.subplots(figsize=(args.w, args.h))
    xs = range(len(labels))
    vals = [v[0] for v in values]
    probs = [v[1] if len(v) > 1 else 0 for v in values]
    bars = ax.bar(xs, vals, color=[C_GREEN, C_GRAY, C_ACCENT][:len(labels)], width=0.5)
    for b, v, p in zip(bars, vals, probs):
        ax.text(b.get_x() + b.get_width() / 2, v, f"{v:g}元\n{p:.0%}", ha="center",
                va="bottom", fontsize=9)
    ax.set_xticks(list(xs))
    ax.set_xticklabels(labels)
    wavg = sum(v * p for v, p in zip(vals, probs))
    ax.axhline(wavg, color=C_MAIN, linestyle="--", linewidth=1.5)
    ax.text(len(labels) - 1, wavg, f" 加权 {wavg:.1f}元", color=C_MAIN, fontsize=10, va="bottom")
    _style(ax, args.title, "目标价（元/股）", "", args.source)
    fig.tight_layout()
    fig.savefig(args.out, bbox_inches="tight", facecolor="white")
    print("saved", args.out)


def main():
    p = argparse.ArgumentParser(description="研报图表生成")
    p.add_argument("kind", choices=["line", "bar", "grouped", "pie", "spark", "dual", "scenario"])
    p.add_argument("--series", required=True, help="数据，格式 标签=值,值|标签=值")
    p.add_argument("--right", default="", help="双轴图右轴数据")
    p.add_argument("--x", default="", help="X轴标签，逗号分隔")
    p.add_argument("--groups", default="", help="分组柱状图组名")
    p.add_argument("--title", default="")
    p.add_argument("--ylabel", default="")
    p.add_argument("--rylabel", default="同比(%)")
    p.add_argument("--xlabel", default="")
    p.add_argument("--source", default="资料来源：本报告整理")
    p.add_argument("--color", default="")
    p.add_argument("--out", required=True)
    p.add_argument("--w", type=float, default=6)
    p.add_argument("--h", type=float, default=3.5)
    args = p.parse_args()
    {"line": line, "bar": bar, "grouped": grouped_bar, "pie": pie,
     "spark": sparkline, "dual": dual_axis, "scenario": scenario}[args.kind](args)


if __name__ == "__main__":
    main()
