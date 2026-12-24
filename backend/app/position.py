"""工具 B：position_limit(cash_cny, budget_cny, es95) 与单股仓位聚合模拟。"""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_FLOOR

from .adapters.market import DemoFixtureProvider, MarketDataUnavailable, TencentProvider
from .risk import HORIZONS, PortfolioError, historical_risk

SYMBOL_PATTERN = re.compile(r"^(?:DEMO|DEMO0[12]|(?:SH|SZ|BJ)?\d{6})$")
DEMO_SYMBOLS = {"DEMO", "DEMO01", "DEMO02"}
PRODUCTION_ENVS = {"production", "prod"}


def _rate_str(value: Decimal) -> str:
    """风险率/比例的十进制字符串：至少两位小数，仅去掉多余的尾随零，不截断已有精度。"""
    text = format(value, "f")
    if "." not in text:
        return text + ".00"
    head, frac = text.split(".", 1)
    frac = frac.rstrip("0")
    if len(frac) < 2:
        frac = frac + "0" * (2 - len(frac))
    return f"{head}.{frac}"


def _pct(value: Decimal) -> str:
    return format((value * Decimal("100")).quantize(Decimal("0.01")), "f") + "%"


def position_limit(cash_cny: int, budget_cny: int, es95: Decimal | str) -> dict:
    """按尾部损失预算与历史 ES95 估算单股仓位上限（人民币整元，向下取整）。"""
    if isinstance(cash_cny, bool) or not isinstance(cash_cny, int) or cash_cny <= 0:
        raise PortfolioError(422, "INVALID_INPUT", "闲钱金额要填大于 0 的整数（元）")
    if (
        isinstance(budget_cny, bool)
        or not isinstance(budget_cny, int)
        or budget_cny < 0
        or budget_cny > cash_cny
    ):
        raise PortfolioError(
            422, "INVALID_INPUT", "亏损预算要填整数，并且不能超过闲钱金额"
        )
    try:
        e = Decimal(str(es95))
    except Exception as exc:
        raise PortfolioError(422, "INVALID_RISK", "风险数据异常，暂时无法给出参考上限") from exc
    if not e.is_finite() or e <= 0:
        raise PortfolioError(422, "INVALID_RISK", "风险数据异常，暂时无法给出参考上限")

    budget_cap = int((Decimal(budget_cny) / e).to_integral_value(rounding=ROUND_FLOOR))
    limit = min(cash_cny, budget_cap)
    weight = Decimal(limit) / Decimal(cash_cny)
    binding = "cash" if Decimal(budget_cny) >= Decimal(cash_cny) * e else "risk_budget"
    warning = "最坏 5% 的平均亏损不代表最多只会亏这么多，某一次实际可能亏得更多。"
    if limit == cash_cny:
        warning += "参考上限已经用上全部闲钱，单押这一只股票，风险会过于集中。"
    return {
        "limit_cny": limit,
        "limit_weight": weight,
        "binding_constraint": binding,
        "warning": warning,
    }


def _validate_int(payload: dict, key: str, label: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise PortfolioError(422, "INVALID_INPUT", f"{label}要填整数（元）")
    return value


def simulate_portfolio(
    payload: dict,
    provider=None,
    environment: str = "local",
) -> dict:
    """聚合接口：先调用历史风险工具 A，再调用仓位上限工具 B。"""
    if not isinstance(payload, dict):
        raise PortfolioError(422, "INVALID_INPUT", "请求格式不对")

    raw_symbol = payload.get("symbol")
    if not isinstance(raw_symbol, str) or not raw_symbol.strip():
        raise PortfolioError(422, "INVALID_INPUT", "缺少股票代码")
    symbol = raw_symbol.strip().upper()
    if not SYMBOL_PATTERN.match(symbol):
        raise PortfolioError(422, "INVALID_INPUT", "股票代码格式不对")
    demo = symbol in DEMO_SYMBOLS
    if demo and str(environment or "").strip().lower() in PRODUCTION_ENVS:
        raise PortfolioError(422, "INVALID_INPUT", "当前环境不支持演示数据（DEMO）")

    as_of = payload.get("as_of")
    if not isinstance(as_of, str) or not as_of.strip():
        raise PortfolioError(422, "INVALID_INPUT", "缺少研究截止日")

    cash = _validate_int(payload, "cash_cny", "闲钱金额")
    if cash <= 0:
        raise PortfolioError(422, "INVALID_INPUT", "闲钱金额要填大于 0 的整数（元）")
    budget = _validate_int(payload, "budget_cny", "亏损预算")
    if budget < 0 or budget > cash:
        raise PortfolioError(
            422, "INVALID_INPUT", "亏损预算要填整数，并且不能超过闲钱金额"
        )
    horizon = payload.get("horizon_days", 20)
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon not in HORIZONS:
        raise PortfolioError(422, "INVALID_INPUT", "持有天数只能选 5、20 或 60 个交易日")

    selected = provider
    if selected is None:
        try:
            selected = DemoFixtureProvider() if demo else TencentProvider()
        except MarketDataUnavailable as exc:
            raise PortfolioError(503, "DATA_UNAVAILABLE", str(exc)) from exc

    risk = historical_risk(symbol, as_of.strip(), horizon, selected)
    limit = position_limit(cash, budget, risk["es95"])

    es_pct = _pct(risk["es95"])
    horizon_label = {
        5: "约一周（5 个交易日）",
        20: "约一个月（20 个交易日）",
        60: "约三个月（60 个交易日）",
    }[horizon]
    risk_note = (
        f"按过去 {risk['windows']} 次「{horizon_label}」的历史表现回测，"
        f"最坏 5% 的情况里，平均亏损约为本金的 {es_pct}。"
        "这只是历史上的平均表现，某一次实际可能亏得更多，"
        "也无法限制持有过程中可能出现的最深跌幅。"
    )

    return {
        "symbol": symbol,
        "data_through": risk["data_through"],
        "source": risk["source"],
        "adjustment": risk["adjustment"],
        "horizon_days": horizon,
        "windows": risk["windows"],
        "tail_windows": risk["tail_windows"],
        "var95": _rate_str(risk["var95"]),
        "es95": _rate_str(risk["es95"]),
        "limit_cny": limit["limit_cny"],
        "limit_weight": _rate_str(limit["limit_weight"]),
        "binding_constraint": limit["binding_constraint"],
        "warning": limit["warning"],
        "overlapping_windows": risk["overlapping_windows"],
        "risk_note": risk_note,
    }
