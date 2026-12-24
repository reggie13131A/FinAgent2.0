"""纯函数金融计算库：脱离模型可独立单测。

约定：
- 输入输出全部 Decimal；展示层才舍入，阈值判断使用未舍入值。
- 缺少输入或口径不成立时抛出 CalcMissing，并给出明确原因，不产生伪结果。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ZERO = Decimal("0")
ONE = Decimal("1")
TEN_THOUSAND = Decimal("10000")


class CalcMissing(Exception):
    """无法计算：缺少输入、分母为零、口径不一致等。"""

    def __init__(self, reason: str, code: str = "missing_input"):
        super().__init__(reason)
        self.reason = reason
        self.code = code


def to_decimal(value: object, name: str = "value") -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or value is None:
        raise CalcMissing(f"缺少输入：{name}", "missing_input")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise CalcMissing(f"输入不是合法数值：{name}={value!r}", "invalid_input") from exc


def _require(**kwargs: Decimal | None) -> None:
    missing = [name for name, value in kwargs.items() if value is None]
    if missing:
        raise CalcMissing(f"缺少输入：{'、'.join(missing)}", "missing_input")


def display(value: Decimal | None, places: int = 2, strip: bool = True) -> str:
    """展示层四舍五入（ROUND_HALF_UP），不改变存储值。"""
    if value is None:
        return "未知"
    quant = Decimal(1).scaleb(-places)
    rounded = value.quantize(quant, rounding=ROUND_HALF_UP)
    text = format(rounded, "f")
    if strip and "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def display_percent(ratio: Decimal | None, places: int = 2) -> str:
    """比例转百分数展示：0.10 -> 10%。"""
    if ratio is None:
        return "未知"
    return f"{display(ratio * Decimal(100), places)}%"


# ---------------------------------------------------------------------------
# 基础指标
# ---------------------------------------------------------------------------


def yoy(current: Decimal | None, prior: Decimal | None) -> Decimal:
    """同比增长率。基数为零或缺失时明确报错。"""
    _require(current=current, prior=prior)
    if prior == ZERO:
        raise CalcMissing("同比基数为零，无法计算同比", "zero_base")
    return (current - prior) / abs(prior)


def gross_margin(revenue: Decimal | None, cost: Decimal | None) -> Decimal:
    _require(revenue=revenue, cost=cost)
    if revenue == ZERO:
        raise CalcMissing("营业收入为零，无法计算毛利率", "zero_denominator")
    return (revenue - cost) / revenue


def ocf_to_net_profit(ocf: Decimal | None, net_profit: Decimal | None) -> Decimal:
    """经营现金流与净利润之比。净利润非正时不机械使用该比率。"""
    _require(ocf=ocf, net_profit=net_profit)
    if net_profit <= ZERO:
        raise CalcMissing("净利润非正，经营现金流与净利润比率不具解释力", "non_positive_profit")
    return ocf / net_profit


def simple_pe(price: Decimal | None, shares: Decimal | None, net_profit: Decimal | None) -> Decimal:
    """简单市盈率：需要同期市价、股本与同口径正盈利，并注明基准日。"""
    _require(price=price, shares=shares, net_profit=net_profit)
    if net_profit <= ZERO:
        raise CalcMissing("盈利非正，简单市盈率不适用", "non_positive_profit")
    market_cap = price * shares
    return market_cap / net_profit


# ---------------------------------------------------------------------------
# 价格传导与情景
# ---------------------------------------------------------------------------


@dataclass
class Sensitivity:
    base_revenue: Decimal
    segment_revenue: Decimal
    price_change: Decimal
    segment_weight: Decimal
    segment_delta: Decimal
    new_revenue: Decimal
    revenue_growth: Decimal


def revenue_sensitivity(
    base_revenue: Decimal | None,
    segment_revenue: Decimal | None,
    company_price_change: Decimal | None,
) -> Sensitivity:
    """仅产品价格变化时：收入变化率 = 基期该产品收入占比 × 公司实际价格变化率。

    销量与其他业务保持不变。这里的价格变化率是公司实际成交价变化率，
    不能直接代入行业报价涨幅。
    """
    _require(
        base_revenue=base_revenue,
        segment_revenue=segment_revenue,
        company_price_change=company_price_change,
    )
    assert base_revenue is not None and segment_revenue is not None and company_price_change is not None
    if base_revenue <= ZERO:
        raise CalcMissing("基期营业收入非正，收入敏感性不适用", "non_positive_base")
    if segment_revenue < ZERO:
        raise CalcMissing("分部收入为负，收入敏感性不适用", "negative_segment")
    weight = segment_revenue / base_revenue
    delta = segment_revenue * company_price_change
    new_revenue = base_revenue + delta
    growth = delta / base_revenue
    return Sensitivity(
        base_revenue=base_revenue,
        segment_revenue=segment_revenue,
        price_change=company_price_change,
        segment_weight=weight,
        segment_delta=delta,
        new_revenue=new_revenue,
        revenue_growth=growth,
    )


@dataclass
class ProfitScenario:
    volume: Decimal
    price: Decimal
    unit_variable_cost: Decimal
    fixed_cost: Decimal
    revenue: Decimal
    profit: Decimal


def scenario_price(base_price: Decimal | None, price_change: Decimal | None) -> Decimal:
    _require(base_price=base_price, price_change=price_change)
    assert base_price is not None and price_change is not None
    return base_price * (ONE + price_change)


def simplified_operating_profit(
    volume: Decimal | None,
    price: Decimal | None,
    unit_variable_cost: Decimal | None,
    fixed_cost: Decimal | None,
) -> ProfitScenario:
    """单一产品简化经营利润 = 销量 ×（单位售价 − 单位变动成本）− 固定成本。"""
    _require(
        volume=volume,
        price=price,
        unit_variable_cost=unit_variable_cost,
        fixed_cost=fixed_cost,
    )
    assert volume is not None and price is not None and unit_variable_cost is not None and fixed_cost is not None
    if volume < ZERO:
        raise CalcMissing("销量为负，简化利润情景不适用", "negative_volume")
    revenue = volume * price
    profit = volume * (price - unit_variable_cost) - fixed_cost
    return ProfitScenario(
        volume=volume,
        price=price,
        unit_variable_cost=unit_variable_cost,
        fixed_cost=fixed_cost,
        revenue=revenue,
        profit=profit,
    )


def threshold_price(
    unit_variable_cost: Decimal | None,
    fixed_cost: Decimal | None,
    target_profit: Decimal | None,
    volume: Decimal | None,
    base_price: Decimal | None = None,
) -> tuple[Decimal, Decimal | None]:
    """销量为正时，临界售价 = 单位变动成本 +（目标利润 + 固定成本）÷ 销量。

    返回 (临界售价, 相对基期售价的涨幅)；无基期售价时涨幅为 None。
    """
    _require(
        unit_variable_cost=unit_variable_cost,
        fixed_cost=fixed_cost,
        target_profit=target_profit,
        volume=volume,
    )
    assert unit_variable_cost is not None and fixed_cost is not None and target_profit is not None and volume is not None
    if volume <= ZERO:
        raise CalcMissing("销量非正，无法倒推临界售价", "non_positive_volume")
    price = unit_variable_cost + (target_profit + fixed_cost) / volume
    change: Decimal | None = None
    if base_price is not None:
        if base_price <= ZERO:
            raise CalcMissing("基期售价非正，无法计算临界涨幅", "non_positive_base")
        change = price / base_price - ONE
    return price, change


def meets_target(profit: Decimal | None, target: Decimal | None) -> bool | None:
    """达标判断使用未舍入值；缺少输入返回 None。"""
    if profit is None or target is None:
        return None
    return profit >= target


def convert_unit(value: Decimal, unit: str) -> tuple[Decimal, str, str]:
    """可转换单位统一到基础单位（元、件），返回 (值, 基础单位, 说明)。"""
    mapping = {
        "万元": (TEN_THOUSAND, "元"),
        "亿元": (Decimal("100000000"), "元"),
        "万元/件": (TEN_THOUSAND, "元/件"),
        "万件": (TEN_THOUSAND, "件"),
        "万吨": (TEN_THOUSAND, "吨"),
        "万米": (TEN_THOUSAND, "米"),
        "亿米": (Decimal("100000000"), "米"),
        "%": (Decimal("0.01"), "比例"),
        "％": (Decimal("0.01"), "比例"),
    }
    if unit in mapping:
        factor, base = mapping[unit]
        return value * factor, base, f"{unit} 换算为 {base}（×{factor}）"
    return value, unit, ""
