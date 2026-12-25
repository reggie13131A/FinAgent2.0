"""Skill 2.4 图表接入：用 skill 自带 charts.py 从已保存快照生成图表。

- 图表数据只来自快照中的已准入变量、用户假设与已复算的计算结果，不引入新数字。
- 每张图带图题（含图型关键词，供 B27 识别）与资料来源行（供 B15 校验），
  按报告章节归位（公司质地 / 投资逻辑 / 财务 / 结论，供 B26 章节分布校验）。
- 缺基础变量时跳过对应图表，由门禁如实反映，不伪造图形数据。
"""
from __future__ import annotations

from .domain.metrics import model_value

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from .domain.schemas import Snapshot
from .skill24 import skill24_root

_CHARTS_MODULE: Any = None


def _charts_module() -> Any:
    global _CHARTS_MODULE
    if _CHARTS_MODULE is not None:
        return _CHARTS_MODULE
    path = skill24_root() / "scripts" / "charts.py"
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location("skill24_charts", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["skill24_charts"] = module
    spec.loader.exec_module(module)
    _CHARTS_MODULE = module
    return module


def charts_available() -> bool:
    try:
        return _charts_module() is not None
    except Exception:
        return False


def _var(snapshot: Snapshot, key: str) -> Decimal | None:
    return model_value(snapshot.variables, key)


def _calc(snapshot: Snapshot, calc_id: str) -> Decimal | None:
    for calc in snapshot.calculations:
        if calc.calc_id == calc_id and calc.output is not None:
            return calc.output
    return None


def _render_heatmap(
    out_path: Path,
    rows: list[str],
    cols: list[str],
    matrix: list[list[float]],
    xlabel: str,
    ylabel: str,
    cbar_label: str,
    fmt: str = "{:.1f}",
) -> None:
    """敏感性热力图（与 skill charts 视觉一致的本地渲染，轴标题可定制）。"""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    plt.rcParams.update(
        {
            "font.sans-serif": ["SimHei", "Microsoft YaHei", "SimSun"],
            "font.family": "sans-serif",
            "axes.unicode_minus": False,
            "font.size": 7.5,
            "savefig.dpi": 300,
        }
    )
    m = np.array(matrix, dtype=float)
    fig, ax = plt.subplots(figsize=(14.5 / 2.54 * 0.82, 6.2 / 2.54 * 0.95))
    im = ax.imshow(m, cmap="RdYlBu_r", aspect="auto")
    ax.set_xticks(np.arange(len(cols)), cols)
    ax.set_yticks(np.arange(len(rows)), rows)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    mid = (m.min() + m.max()) / 2
    span = (m.max() - m.min()) or 1.0
    for i in range(m.shape[0]):
        for j in range(m.shape[1]):
            v = m[i, j]
            ax.text(
                j,
                i,
                fmt.format(v),
                ha="center",
                va="center",
                fontsize=7.2,
                color="white" if abs(v - mid) > span * 0.32 else "#1A1A1A",
            )
    ax.set_xticks(np.arange(-0.5, len(cols), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(rows), 1), minor=True)
    ax.grid(which="minor", color="white", lw=1.0)
    ax.tick_params(which="minor", length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.036, pad=0.02)
    cb.set_label(cbar_label, fontsize=7)
    cb.ax.tick_params(labelsize=6.5)
    cb.outline.set_visible(False)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, bbox_inches="tight", pad_inches=0.04, facecolor="white", dpi=300)
    plt.close(fig)


def _pct(value: float) -> str:
    return f"{value * 100:+.0f}%"


def _charts_price_case(snapshot: Snapshot, out_dir: Path, mod: Any) -> list[dict[str, Any]]:
    """有销量/售价/单位变动成本/固定成本基础变量时：情景利润、驱动、结构、敏感性。"""
    volume = _var(snapshot, "volume_units")
    price = _var(snapshot, "base_price_cny_per_unit")
    uvc = _var(snapshot, "unit_variable_cost_cny")
    fixed = _var(snapshot, "fixed_cost_cny")
    if None in (volume, price, uvc, fixed) or volume <= 0 or price <= 0 or uvc <= 0 or fixed < 0:
        return []
    vol_wan = float(volume) / 1e4  # 万件
    price_f, uvc_f = float(price), float(uvc)
    fixed_wan = float(fixed) / 1e4
    pc = float(snapshot.assumptions.get("price_change", Decimal("0")))
    target_wan = None
    target_cny = snapshot.assumptions.get("target_profit_cny")
    if target_cny is not None:
        target_wan = float(target_cny) / 1e4

    def profit_at(price_change: float = 0.0, cost_change: float = 0.0) -> float:
        return vol_wan * (price_f * (1 + price_change) - uvc_f * (1 + cost_change)) - fixed_wan

    base_rev = vol_wan * price_f
    base_var_cost = vol_wan * uvc_f
    base_profit = profit_at(0.0)
    scn_profit = profit_at(pc)
    price_effect = vol_wan * price_f * pc
    year = snapshot.as_of.strftime("%Y")
    source = "已准入证据变量、用户假设与本报告测算（口径：简化经营利润=收入-变动成本-固定成本）"

    charts: list[dict[str, Any]] = []

    def add(key: str, chapter: str, kind: str, caption: str, path: Path) -> None:
        charts.append(
            {"key": key, "chapter": chapter, "kind": kind, "caption": caption, "source": source, "path": str(path)}
        )

    # 1) 质地：基期成本与利润结构（环形图）
    p1 = out_dir / "fig_cost_structure.png"
    mod.render(
        "donut",
        str(p1),
        labels=["变动成本", "固定成本", "经营利润"],
        values=[base_var_cost, fixed_wan, max(base_profit, 0.0)],
        center=f"基期收入\n{base_rev:.0f}万元",
    )
    add("cost_structure", "一、公司质地", "donut", f"{year}年基期成本与经营利润结构（环形图，万元）", p1)

    # 2) 投资逻辑：利润驱动拆解（瀑布图）
    p2 = out_dir / "fig_profit_bridge.png"
    mod.render(
        "waterfall",
        str(p2),
        labels=["基期经营利润", "价格变动影响"],
        values=[base_profit, price_effect],
        total_label="情景经营利润",
        ylabel="万元",
    )
    add("profit_bridge", "二、投资逻辑与驱动链", "waterfall", f"{year}年简化经营利润驱动拆解（瀑布图，万元）", p2)

    # 3) 财务：基期与情景利润对比（柱状图）
    p3 = out_dir / "fig_profit_compare.png"
    mod.render(
        "bar",
        str(p3),
        x=["基期经营利润", "情景经营利润"],
        values=[base_profit, scn_profit],
        ylabel="万元",
        hline=target_wan,
        hline_label="目标利润" if target_wan is not None else "",
    )
    add(
        "profit_compare",
        "三、财务与情景测算",
        "bar",
        f"{year}年基期与情景简化经营利润对比（柱状图，万元；价格假设{_pct(pc)}）",
        p3,
    )

    # 4) 财务：售价 × 单位变动成本 敏感性（热力图）
    price_steps = [-0.10, -0.05, 0.0, 0.05, 0.10]
    cost_steps = [-0.10, -0.05, 0.0, 0.05, 0.10]
    matrix = [[round(profit_at(dp, dc), 2) for dc in cost_steps] for dp in price_steps]
    p4 = out_dir / "fig_sensitivity_heatmap.png"
    _render_heatmap(
        p4,
        rows=[_pct(x) for x in price_steps],
        cols=[_pct(x) for x in cost_steps],
        matrix=matrix,
        xlabel="单位变动成本变动",
        ylabel="售价变动",
        cbar_label="经营利润（万元）",
    )
    add("sensitivity_heatmap", "三、财务与情景测算", "heatmap", f"{year}年经营利润对售价与单位变动成本的敏感性（热力图，万元）", p4)

    # 5) 财务：经营利润随售价变动趋势（迷你图）
    trend = [profit_at(dp) for dp in price_steps]
    p5 = out_dir / "fig_profit_trend.png"
    mod.render("sparkline", str(p5), values=trend, width_cm=6.0, height_cm=1.1)
    add("profit_trend", "三、财务与情景测算", "sparkline", f"{year}年经营利润随售价变动趋势（迷你图，万元）", p5)

    # 6) 结论：不同售价情景利润与目标对比（柱状图）
    p6 = out_dir / "fig_scenarios_vs_target.png"
    mod.render(
        "bar",
        str(p6),
        x=[_pct(x) for x in price_steps],
        values=[round(v, 2) for v in trend],
        ylabel="万元",
        hline=target_wan,
        hline_label="目标利润" if target_wan is not None else "",
    )
    add("scenarios_vs_target", "五、核心结论", "bar", f"{year}年不同售价情景下经营利润与目标对比（柱状图，万元）", p6)

    return charts


def _charts_revenue_case(snapshot: Snapshot, out_dir: Path, mod: Any) -> list[dict[str, Any]]:
    """缺利润表基础变量但有公司收入与分部收入时：收入结构、增速拉动与敏感性。"""
    total = _var(snapshot, "total_revenue_cny")
    cloth = _var(snapshot, "cloth_revenue_cny")
    if total is None or cloth is None or total <= 0 or cloth <= 0 or cloth >= total:
        return []
    total_f, cloth_f = float(total), float(cloth)
    other_f = total_f - cloth_f
    year = snapshot.as_of.strftime("%Y")
    growth = 0.10  # 情景：电子布收入增长 10%
    scn_cloth = cloth_f * (1 + growth)
    scn_total = other_f + scn_cloth
    scn_growth = scn_total / total_f - 1
    source = "已准入证据变量与本报告测算（情景：电子布收入增长10%，其他业务收入不变）"

    charts: list[dict[str, Any]] = []

    def add(key: str, chapter: str, kind: str, caption: str, path: Path) -> None:
        charts.append(
            {"key": key, "chapter": chapter, "kind": kind, "caption": caption, "source": source, "path": str(path)}
        )

    # 1) 质地：收入结构（环形图）
    p1 = out_dir / "fig_revenue_structure.png"
    mod.render(
        "donut",
        str(p1),
        labels=["电子布业务收入", "其他业务收入"],
        values=[cloth_f, other_f],
        center=f"公司收入\n{total_f:.0f}",
    )
    add("revenue_structure", "一、公司质地", "donut", f"{year}年公司收入结构：电子布与其他业务（环形图，基期口径）", p1)

    # 2) 投资逻辑：增速拉动（柱状图）
    p2 = out_dir / "fig_growth_pull.png"
    mod.render(
        "bar",
        str(p2),
        x=["电子布收入增速", "公司收入增速"],
        values=[round(growth * 100, 2), round(scn_growth * 100, 2)],
        ylabel="%",
    )
    add("growth_pull", "二、投资逻辑与驱动链", "bar", f"{year}年电子布收入增长10%对公司收入增速的拉动（柱状图，%）", p2)

    # 3) 财务：敏感性热力图（电子布增速 × 其他业务增速 → 公司收入增速）
    cloth_steps = [-0.10, 0.0, 0.10, 0.20]
    other_steps = [-0.05, 0.0, 0.05]
    matrix = []
    for g1 in cloth_steps:
        row = []
        for g2 in other_steps:
            new_total = cloth_f * (1 + g1) + other_f * (1 + g2)
            row.append(round((new_total / total_f - 1) * 100, 2))
        matrix.append(row)
    p3 = out_dir / "fig_revenue_sensitivity.png"
    _render_heatmap(
        p3,
        rows=[_pct(x) for x in cloth_steps],
        cols=[_pct(x) for x in other_steps],
        matrix=matrix,
        xlabel="其他业务收入增速",
        ylabel="电子布收入增速",
        cbar_label="公司收入增速（%）",
    )
    add("revenue_sensitivity", "三、财务与情景测算", "heatmap", f"{year}年公司收入增速对电子布与其他业务增速的敏感性（热力图，%）", p3)

    # 4) 财务：公司收入随电子布增速变化（迷你图）
    trend = [cloth_f * (1 + g1) + other_f for g1 in cloth_steps]
    p4 = out_dir / "fig_revenue_trend.png"
    mod.render("sparkline", str(p4), values=trend, width_cm=6.0, height_cm=1.1)
    add("revenue_trend", "三、财务与情景测算", "sparkline", f"{year}年公司收入随电子布收入增速变化趋势（迷你图，基期口径）", p4)

    # 5) 结论：基期与情景公司收入对比（柱状图）
    p5 = out_dir / "fig_revenue_compare.png"
    mod.render(
        "bar",
        str(p5),
        x=["基期公司收入", "情景公司收入"],
        values=[round(total_f, 2), round(scn_total, 2)],
        ylabel="元",
    )
    add("revenue_compare", "五、核心结论", "bar", f"{year}年电子布收入增长10%前后公司收入对比（柱状图，基期口径）", p5)

    return charts


def generate_charts(snapshot: Snapshot, out_dir: str | Path) -> list[dict[str, Any]]:
    """按快照数据生成图表 PNG；返回按报告章节顺序排列的图表清单（无可用数据时返回空列表）。"""
    mod = None
    try:
        mod = _charts_module()
    except Exception:
        mod = None
    if mod is None:
        return []
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    charts = _charts_price_case(snapshot, out, mod)
    if not charts:
        charts = _charts_revenue_case(snapshot, out, mod)
    return charts or _financial_charts(snapshot, out, mod)


def _financial_charts(snapshot, out, mod):
    from .report_data import financial_periods
    periods = financial_periods(snapshot)
    charts = []
    fin = "三、财务与情景测算"

    def add(key, chapter, kind, caption, variables, **kwargs):
        path = out / f"fig_{key}.png"
        if kind == "heatmap":
            _render_heatmap(path, **kwargs)
        else:
            mod.render(kind, str(path), **kwargs)
        charts.append(dict(key=key, chapter=chapter, kind=kind, caption=caption, path=str(path),
                           source="合并财务报表及据此测算", evidence_ids=[v.source_evidence_id for v in variables]))

    for key, label, chapter in [("total_assets", "总资产", fin), ("monetary_funds", "货币资金", "二、投资逻辑与驱动链"), ("total_assets_conclusion", "总资产", "五、核心结论")]:
        series = {d: row["total_assets" if key == "total_assets_conclusion" else key] for d, row in periods.items() if ("total_assets" if key == "total_assets_conclusion" else key) in row}
        if len(series) >= 2:
            add(key, chapter, "bar", f"各报告期末{label}（柱状图，亿元）", series.values(),
                x=list(series), values=[float(v.value)/1e8 for v in series.values()], ylabel="亿元")
    for date, row in reversed(periods.items()):
        if not date.endswith("12-31") or not {"operating_revenue", "operating_cost"} <= row.keys():
            continue
        base = [row["operating_revenue"], row["operating_cost"]]
        rev, cost = [float(v.value)/1e8 for v in base]
        if not rev > cost > 0:
            continue
        year = date[:4]
        add("margin", "一、公司质地", "donut", f"{year}年营业收入分解（环形图，亿元）", base,
            labels=["营业成本", "毛利"], values=[cost, rev-cost], center=f"毛利率\n{1-cost/rev:.1%}")
        steps = [-.10, -.05, 0, .05, .10]
        labels = [_pct(x) for x in steps]
        add("stress", fin, "heatmap", f"{year}年基准毛利敏感性（热力图，亿元，假设情景）", base,
            rows=labels, cols=labels, matrix=[[rev*(1+a)-cost*(1+b) for b in steps] for a in steps],
            xlabel="营业成本变动", ylabel="营业收入变动", cbar_label="毛利（亿元）")
        add("stress_line", fin, "sparkline", f"{year}年成本固定、收入从−10%至+10%每步5%时的毛利（迷你图，情景）",
            base, values=[rev*(1+a)-cost for a in steps], width_cm=6., height_cm=1.1)
        if {"ocf", "icf", "financing_cf"} <= row.keys():
            flows = [row[k] for k in ("ocf", "icf", "financing_cf")]
            add("flows", fin, "bar", f"{year}年三类现金流量净额（柱状图，亿元）", flows,
                x=["经营", "投资", "筹资"], values=[float(v.value)/1e8 for v in flows], ylabel="亿元")
        break
    return charts
