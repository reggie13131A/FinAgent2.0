#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
风险收益指标自算脚本（研报写作 Skill 配套工具）

用途：
    当数据源（如东方财富妙想）只返回标的的日线收盘价序列、但未直接给出
    索提诺比率 / 信息比率 / 超额收益 / 回撤修复天数 等指标时，
    用本脚本基于原始价格序列自行计算，并对齐到"日频"口径。

    【铁律】自算结果必须在研报中标注为"本报告测算"，并附计算口径，
    与数据源直接披露的指标值区分，不得混用（见 ch3 测算值≠披露值纪律）。

输入：
    - 标的每日收盘价（前复权或后复权，口径须在研报中声明）
    - 可选：基准（沪深300 / 行业指数）每日收盘点位或每日涨跌幅序列
    - 无风险利率（年化，默认 0.02，须按当期实际值覆盖）

用法示例：
    python risk_metrics.py \
        --stock 标的收盘价.csv \
        --benchmark 基准收盘点位.csv \
        --risk_free 0.02 \
        --benchmark_is_pct   # 若基准给的是"逐日涨跌幅%"而非收盘点位

输出：
    打印各指标计算结果 + 计算口径说明。
"""

import argparse
import math
import sys


def parse_close(path, is_pct=False):
    """读取两列文本：日期,值。返回 (dates, floats)。
    支持值为 '33.80元' / '-0.4483%' 等形式，自动剥离单位与百分号。"""
    dates, vals = [], []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p for p in line.replace(",", " ").split() if p]
            if len(parts) < 2:
                continue
            d, v = parts[0], parts[1]
            v = v.replace("元", "").replace("%", "").strip()
            try:
                num = float(v)
            except ValueError:
                continue
            if is_pct:
                num = num / 100.0  # 百分比 -> 小数收益
            dates.append(d)
            vals.append(num)
    return dates, vals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stock", required=True, help="标的日收盘价文件（日期,收盘价）")
    ap.add_argument("--benchmark", help="基准日序列文件（日期,收盘点位 或 涨跌幅%）")
    ap.add_argument("--benchmark_is_pct", action="store_true",
                    help="基准文件给的是逐日涨跌幅%而非收盘点位")
    ap.add_argument("--risk_free", type=float, default=0.02, help="无风险利率(年化小数)")
    ap.add_argument("--days_per_year", type=int, default=252, help="年交易日数")
    ap.add_argument("--target_return", type=float, default=0.0,
                    help="索提诺下行波动阈值(默认0，即只计负收益为下行)")
    args = ap.parse_args()

    d_stock, c_stock = parse_close(args.stock, is_pct=False)
    n = len(c_stock)
    if n < 2:
        print("错误：标的收盘价序列不足"); sys.exit(1)

    # 日收益率
    rets = [(c_stock[i] / c_stock[i - 1] - 1) for i in range(1, n)]
    n_rets = len(rets)

    # 累计收益、年化收益
    total_ret = c_stock[-1] / c_stock[0] - 1
    ann_ret = (1 + total_ret) ** (args.days_per_year / n_rets) - 1

    # 年化波动率
    mean_r = sum(rets) / n_rets
    var = sum((r - mean_r) ** 2 for r in rets) / (n_rets - 1)
    ann_vol = math.sqrt(var) * math.sqrt(args.days_per_year)

    # 下行波动率（索提诺分母）
    downside = [min(r - args.target_return, 0.0) for r in rets]
    down_var = sum(x ** 2 for x in downside) / (n_rets - 1)
    down_vol = math.sqrt(down_var) * math.sqrt(args.days_per_year)

    # 夏普 / 索提诺
    sharpe = (ann_ret - args.risk_free) / ann_vol if ann_vol > 0 else None
    sortino = (ann_ret - args.risk_free) / down_vol if down_vol > 0 else None

    # 最大回撤 + 修复天数
    peak = c_stock[0]; peak_i = 0
    max_dd = 0.0; max_dd_peak_i = 0; max_dd_trough_i = 0
    for i in range(n):
        if c_stock[i] > peak:
            peak = c_stock[i]; peak_i = i
        dd = c_stock[i] / peak - 1
        if dd < max_dd:
            max_dd = dd; max_dd_peak_i = peak_i; max_dd_trough_i = i
    recover_days = None
    if max_dd < 0:
        j = max_dd_trough_i
        while j < n and c_stock[j] < c_stock[max_dd_peak_i]:
            j += 1
        if j < n:
            recover_days = j - max_dd_trough_i

    # 超额收益 & 信息比率
    excess_ann = None; info_ratio = None
    if args.benchmark:
        d_b, c_b = parse_close(args.benchmark, is_pct=args.benchmark_is_pct)
        if args.benchmark_is_pct:
            # 基准给的是逐日涨跌幅%，需对齐长度
            b_rets = c_b[:n_rets]
        else:
            # 基准给的是收盘点位，转日收益率（按长度对齐，取共同尾部）
            b_close = c_b[-n:] if len(c_b) >= n else c_b
            b_rets = [b_close[i] / b_close[i - 1] - 1 for i in range(1, len(b_close))]
        # 对齐：以标的收益长度为基准，截取尾部
        k = min(n_rets, len(b_rets))
        ex = [rets[i] - b_rets[len(b_rets) - k + i] for i in range(k)]
        ex_ann = (1 + sum(ex)) ** (args.days_per_year / k) - 1 if k else None
        ex_mean = sum(ex) / k if k else 0
        ex_var = sum((x - ex_mean) ** 2 for x in ex) / (k - 1) if k > 1 else 0
        ex_vol = math.sqrt(ex_var) * math.sqrt(args.days_per_year)
        info_ratio = ex_ann / ex_vol if ex_vol > 0 else None

    # 输出
    print("=" * 56)
    print(f"样本区间：{d_stock[0]} ~ {d_stock[-1]}（{n_rets} 个交易日收益观测）")
    print("=" * 56)
    print(f"累计收益      {total_ret*100:.2f}%")
    print(f"年化收益率    {ann_ret*100:.2f}%")
    print(f"年化波动率    {ann_vol*100:.2f}%")
    print(f"夏普比率      {sharpe:.3f}" if sharpe is not None else "夏普比率      n/a")
    print(f"索提诺比率    {sortino:.3f}" if sortino is not None else "索提诺比率    n/a")
    print(f"最大回撤      {max_dd*100:.2f}%")
    print(f"回撤修复天数  {recover_days} 天" if recover_days is not None else "回撤修复天数  未修复(截至区间末)")
    if excess_ann is not None:
        print(f"年化超额收益  {excess_ann*100:.2f}%（相对基准）")
    if info_ratio is not None:
        print(f"信息比率      {info_ratio:.3f}")
    print("-" * 56)
    print("计算口径说明（写入研报）：")
    print(f"  · 频率：日频，年化按 {args.days_per_year} 个交易日折算")
    print(f"  · 无风险利率：{args.risk_free*100:.1f}%（须按当期实际值核对）")
    print(f"  · 下行波动阈值：{args.target_return*100:.1f}%（索提诺分母，仅负收益计入）")
    print("  · 收盘价口径：前复权/后复权（请按实际数据来源声明）")
    print("  · 以上为【本报告测算】值，非数据源直接披露，需与披露值区分标注")


if __name__ == "__main__":
    main()
