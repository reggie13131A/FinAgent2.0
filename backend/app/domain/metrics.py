"""研报 Skill 2.4 第零章 §2 的指标定义。只按明确别名归一，不做模糊匹配。"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .schemas import Variable

VERSION = "1.0"
# dataset -> [(东财字段, 中文标签, 标准变量键)]
METRIC_MAP: dict[str, list[tuple[str, str, str]]] = {
    "financial_income": [
        ("TOTAL_OPERATE_INCOME", "营业总收入", "total_revenue_cny"),
        ("OPERATE_INCOME", "营业收入", "operating_revenue_cny"),
        ("OPERATE_COST", "营业成本", "operating_cost_cny"),
        ("OPERATE_PROFIT", "营业利润", "operating_profit_cny"),
        ("TOTAL_PROFIT", "利润总额", "total_profit_cny"),
        ("NETPROFIT", "净利润", "net_profit_cny"),
        ("PARENT_NETPROFIT", "归属于母公司股东的净利润", "net_profit_attributable_cny"),
        ("DEDUCT_PARENT_NETPROFIT", "扣除非经常性损益后的归母净利润", "deducted_net_profit_cny"),
    ],
    "financial_balance": [
        ("TOTAL_ASSETS", "资产总计", "total_assets_cny"),
        ("TOTAL_LIABILITIES", "负债合计", "total_liabilities_cny"),
        ("TOTAL_EQUITY", "所有者权益合计", "total_equity_cny"),
        ("TOTAL_PARENT_EQUITY", "归属于母公司股东权益合计", "equity_attributable_cny"),
        ("MONETARYFUNDS", "货币资金", "monetary_funds_cny"),
    ],
    "financial_cash": [
        ("NETCASH_OPERATE", "经营活动产生的现金流量净额", "ocf_cny"),
        ("NETCASH_INVEST", "投资活动产生的现金流量净额", "icf_cny"),
        ("NETCASH_FINANCE", "筹资活动产生的现金流量净额", "financing_cf_cny"),
    ],
}


@dataclass(frozen=True)
class Metric:
    label: str
    unit: str
    aliases: tuple[str, ...] = ()
    definition: str = ""
    timing: str = "flow"
    dataset: str = ""


_EXTRA = {
    "operating_revenue_cny": ("营收",),
    "net_profit_cny": ("净利润合计",),
    "net_profit_attributable_cny": ("归母净利", "归母净利润", "归属于母公司股东净利润"),
    "deducted_net_profit_cny": ("扣非净利润", "扣非净利", "扣非归母净利润", "扣非归母净利"),
    "total_assets_cny": ("总资产",),
    "total_liabilities_cny": ("总负债",),
    "ocf_cny": ("经营现金流", "经营活动现金流量净额", "经营现金流净额"),
}
METRICS = {
    key: Metric(label, "元", (field, *_EXTRA.get(key, ())),
                "含少数股东损益" if key == "net_profit_cny" else label,
                "point_in_time" if dataset == "financial_balance" else "flow", dataset)
    for dataset, rows in METRIC_MAP.items() for field, label, key in rows
}
METRICS.update({
    "main_business_revenue_cny": Metric("主营业务收入", "元", ("主营收入",)),
    "segment_revenue_cny": Metric("分部收入", "元", ("segment_revenue",), "必须指定业务分部"),
    "cloth_revenue_cny": Metric("电子布业务收入", "元", ("电子布收入", "电子布分部收入")),
    "net_margin": Metric("净利率", "比例", (), "归母净利润 ÷ 营业收入"),
    "deducted_net_margin": Metric("扣非净利率", "比例", (), "扣非归母净利润 ÷ 营业收入"),
    "gross_margin": Metric("综合毛利率", "比例", ("毛利率",), "（营业收入 − 营业成本）÷ 营业收入"),
    "segment_gross_margin": Metric("分部毛利率", "比例", ("分业务毛利率",), "限定同一分部的收入与成本"),
    "roe": Metric("加权平均净资产收益率", "比例", ("ROE",), "按加权平均净资产口径"),
    "eps_weighted": Metric("加权平均股本每股收益", "元/股", (), "归母净利润 ÷ 加权平均股本"),
    "eps_latest": Metric("最新股本每股收益", "元/股", (), "归母净利润 ÷ 最新总股本"),
    "free_float_cap_cny": Metric("自由流通市值", "元", (), "剔除限售及大股东锁定股份，须核对解禁明细", "point_in_time"),
    "volume_units": Metric("销量", "件/吨/米", ("volume", "销售量")),
    "base_price_cny_per_unit": Metric("基期平均售价", "元/件", ("price",)),
    "unit_variable_cost_cny": Metric("单位变动成本", "元/件", ("unit_variable_cost",)),
    "fixed_cost_cny": Metric("固定成本", "元", ("fixed_cost",)),
})
ALIASES = {name.casefold(): key for key, spec in METRICS.items()
           for name in (key, spec.label, *spec.aliases)}
ALIASES["total_revenue"] = "total_revenue_cny"

RULES = {
    "期间": "FY 全年，单季与年初至今累计分列，资产负债表用期末时点。LF 最新财年，TTM 滚动十二个月，不混算。",
    "性质": "A 须有一手公告，E 为我方预测，一致预期为数据源汇总，假设与测算分列。聚合数据不标为一手披露。",
    "范围": "合并与母公司、整体与分部不可替换。币种不同不合并，不自动换汇。",
    "估值": "注明股价复权方式、股本口径、财年和倍数分母，负或极小分母不用于估值。",
}


def dictionary():
    return {"version": VERSION, "rules": RULES.copy(),
            "metrics": {k: asdict(v) for k, v in METRICS.items()}}


def canonical_key(name: str) -> str:
    return ALIASES.get(name.strip().casefold(), name.strip())


def period_key(period: str | None) -> str:
    text = (period or "").strip().upper()
    annual = re.fullmatch(r"(?:FY)?(\d{4})(?:FY|年|年度|A|E)?", text)
    if annual:
        return annual[1] + "-12-31"
    quarter = re.fullmatch(r"(\d{4})(Q[1-4]|H1)", text)
    if quarter:
        return quarter[1] + "-" + {"Q1":"03-31", "Q2":"06-30", "H1":"06-30", "Q3":"09-30", "Q4":"12-31"}[quarter[2]]
    return text


def normalize(var: Variable) -> Variable:
    v = var.model_copy(deep=True)
    v.variable_key = canonical_key(v.variable_key)
    v.currency = {"人民币":"CNY", "RMB":"CNY", "美元":"USD", "港币":"HKD"}.get(
        v.currency.strip().upper(), v.currency.strip().upper())
    scope = (v.consolidation or "").strip()
    v.consolidation = {"合并报表":"合并", "合并口径":"合并", "母公司报表":"母公司"}.get(scope, scope or None)
    v.segment = (v.segment or "").strip() or None
    if v.segment in ("全部业务", "公司整体", "整体"):
        v.segment = None
    if v.variable_key == "cloth_revenue_cny" and not v.segment:
        v.segment = "电子布"
    if v.segment and v.variable_key == "gross_margin":
        v.variable_key = "segment_gross_margin"
    if v.segment and v.variable_key == "operating_revenue_cny":
        v.variable_key = "segment_revenue_cny"
    spec = METRICS.get(v.variable_key)
    if spec:
        v.label = spec.label
        if spec.timing == "point_in_time":
            v.period_type = "point_in_time"
    return v


def invalid_basis(v: Variable) -> str:
    spec = METRICS.get(v.variable_key)
    if not spec or v.provenance != "evidence":
        return ""
    if spec.unit.startswith("元") and v.currency != "CNY":
        return f"币种 {v.currency} 与人民币指标不符"
    if spec.unit.startswith("元") and v.unit != spec.unit:
        return f"单位应为{spec.unit}，收到{v.unit or '未注明'}"
    if spec.unit == "比例" and v.unit != "比例":
        return "比率单位应为比例或百分数"
    if v.variable_key.startswith("segment_") and not v.segment:
        return "缺少分部名称"
    if v.variable_key == "cloth_revenue_cny" and v.segment != "电子布":
        return "电子布收入与分部不一致"
    if spec.timing == "flow" and v.period_type == "point_in_time":
        return "期间指标不能使用期末时点"
    period = (v.period or "").upper()
    if period.endswith("E") and v.value_type == "actual":
        return "预测期间不得登记为实绩"
    if period.endswith("A") and v.value_type != "actual":
        return "实际期间不得登记为预测或假设"
    if re.fullmatch(r"\d{4}(Q[1-4]|H1)", period) and v.period_type == "annual":
        return "季度或半年度必须标明单季或累计"
    return ""


def baseline(variables):
    """无期间选择器的旧公式只取最近实绩。预测和一致预期不填补实绩。"""
    result = {}
    for v in variables:
        if v.provenance == "assumption":
            result[v.variable_key] = v
            continue
        if v.value_type != "actual" or v.provenance != "evidence":
            continue
        prev = result.get(v.variable_key)
        if not prev or (prev.provenance != "assumption" and period_key(v.period) > period_key(prev.period)):
            result[v.variable_key] = v
    return result


DRIVERS = ("volume_units", "base_price_cny_per_unit", "unit_variable_cost_cny", "fixed_cost_cny")


def incompatible_inputs(values):
    """现有情景模型使用件、元/件。其他计量基础不能直接代入。"""
    rows = [v for v in values if v.provenance == "evidence"]
    if len({(period_key(v.period), v.period_type) for v in rows}) > 1:
        return "基准输入的期间或单季/累计口径不一致"
    if len({(v.currency, v.consolidation) for v in rows}) > 1:
        return "基准输入的币种或合并范围不一致"
    drivers = [v for v in rows if v.variable_key in DRIVERS]
    if len({v.segment for v in drivers}) > 1:
        return "销量、价格和成本的业务分部不一致"
    if any(v.variable_key == "volume_units" and v.unit != "件" for v in drivers):
        return "当前模型采用元/件，销量单位与模型不匹配"
    return ""


def model_value(variables, key):
    selected = baseline(variables)
    group = DRIVERS if key in DRIVERS else ("cloth_revenue_cny", "total_revenue_cny")
    if incompatible_inputs([selected[k] for k in group if k in selected]):
        return None
    var = selected.get(key)
    return var.value if var and var.provenance == "evidence" else None
