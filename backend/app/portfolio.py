"""第四阶段 V0.2/V0.3：共同收益矩阵、精确尾部统计与持仓贡献。

- build_windows：按上海交易日历取最近 1,260 个已收盘交易日，先建日历再放价格，
  同一行始终对应同一对起止日期，任何一只证券缺价只剔除受影响的行并单独计数。
- returns_matrix：接口层入参校验与行情提供器选择。
- tail / account：与规格第 5.3 节一致的精确分数实现，供测试与后续服务端复用。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from math import isfinite

from .adapters.market import (
    DemoFixtureProvider,
    InvalidSymbol,
    MarketDataUnavailable,
    QuoteProvider,
    TencentProvider,
    normalize_symbol,
)
from .risk import (
    HORIZONS,
    MIN_WINDOWS,
    SH_TZ,
    PortfolioError,
    _align_closes,
    _parse_as_of,
    _window_dates,
)

TAIL_PCTS = (5, 10, 20, 30)
MAX_SYMBOLS = 30
DEMO_SYMBOLS = {"DEMO", "DEMO01", "DEMO02"}
PRODUCTION_ENVS = {"production", "prod"}


def _canonical_key(symbol: str) -> str:
    s = symbol.strip().upper()
    if len(s) == 8 and s[:2] in ("SH", "SZ", "BJ") and s[2:].isdigit():
        return s[2:]
    return s


def _normalize_symbol(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise PortfolioError(422, "INVALID_INPUT", "证券代码格式不对")
    s = raw.strip().upper()
    if s in DEMO_SYMBOLS:
        return s
    try:
        normalize_symbol(s)
    except InvalidSymbol as exc:
        raise PortfolioError(
            422, "INVALID_INPUT", f"证券代码格式不对：{raw.strip()}（支持 6 位 A 股或场内 ETF 代码）"
        ) from exc
    return s


def _dec_str(value: Decimal) -> str:
    """收益率的十进制字符串：至少保留两位小数，去掉多余的尾随零，不截断精度。"""
    text = format(value, "f")
    if "." not in text:
        text = text + ".00"
    head, frac = text.split(".", 1)
    frac = frac.rstrip("0")
    if len(frac) < 2:
        frac = frac + "0" * (2 - len(frac))
    if head in ("-0", "0", "+0") and set(frac) == {"0"}:
        return "0.00"
    return f"{head}.{frac}"


def build_windows(
    symbols: list[str],
    as_of: str,
    horizon_days: int,
    provider: QuoteProvider,
    now_dt: datetime | None = None,
) -> dict:
    """按交易日对齐多只证券的复权收盘价，生成共同 H 日收益矩阵。"""
    if (
        isinstance(horizon_days, bool)
        or not isinstance(horizon_days, int)
        or horizon_days not in HORIZONS
    ):
        raise PortfolioError(422, "INVALID_INPUT", "持有天数只能选 5、20 或 60 个交易日")
    if not symbols:
        raise PortfolioError(422, "INVALID_INPUT", "请至少提供一个证券代码")

    as_of_date, as_of_closed = _parse_as_of(as_of)
    now = now_dt or datetime.now(SH_TZ)
    end_date = min(as_of_date, now.date())
    fetch_start = end_date - timedelta(days=365 * 6 + 60)

    try:
        calendar = provider.trading_dates(fetch_start, end_date)
    except InvalidSymbol as exc:
        raise PortfolioError(422, "INVALID_INPUT", f"标的代码不合法：{exc}") from exc
    except MarketDataUnavailable as exc:
        raise PortfolioError(503, "DATA_UNAVAILABLE", str(exc)) from exc

    window_dates = _window_dates(calendar, as_of_date, as_of_closed, now)
    if not window_dates:
        raise PortfolioError(503, "DATA_UNAVAILABLE", "这个日期之前没有可用的开市日数据")

    aligned_by_symbol: list[list[Decimal | None]] = []
    last_valid_dates: list[date] = []
    for sym in symbols:
        try:
            quote_rows = provider.daily_closes(sym, window_dates[0], window_dates[-1])
        except InvalidSymbol as exc:
            raise PortfolioError(422, "INVALID_INPUT", f"标的代码不合法：{exc}") from exc
        except MarketDataUnavailable as exc:
            raise PortfolioError(503, "DATA_UNAVAILABLE", str(exc)) from exc
        aligned, last_valid = _align_closes(window_dates, quote_rows)
        aligned_by_symbol.append(aligned)
        last_valid_dates.append(last_valid)

    effective_as_of = min(last_valid_dates)

    # 截至有效截止日的最近收盘价（用来把「持有多少股」折算成市值）
    eff_index = window_dates.index(effective_as_of)
    last_close: dict[str, str] = {}
    for sym, aligned in zip(symbols, aligned_by_symbol):
        price: Decimal | None = None
        for j in range(eff_index, -1, -1):
            if aligned[j] is not None:
                price = aligned[j]
                break
        if price is not None:
            last_close[sym] = _dec_str(price)

    names: dict[str, str] = {}
    names_func = getattr(provider, "names", None)
    if callable(names_func):
        try:
            got = names_func(list(symbols))
            if isinstance(got, dict):
                names = {str(k): str(v) for k, v in got.items() if v}
        except Exception:
            names = {}

    missing = {sym: 0 for sym in symbols}
    dropped_count = 0
    rows: list[dict] = []

    with localcontext() as ctx:
        ctx.prec = 28
        for t in range(horizon_days, len(window_dates)):
            bad_indexes: list[int] = []
            for i, aligned in enumerate(aligned_by_symbol):
                if any(p is None for p in aligned[t - horizon_days : t + 1]):
                    bad_indexes.append(i)
            if bad_indexes:
                dropped_count += 1
                for i in bad_indexes:
                    missing[symbols[i]] += 1
                continue
            returns: list[str] = []
            for aligned in aligned_by_symbol:
                prev = aligned[t - horizon_days]
                curr = aligned[t]
                assert prev is not None and curr is not None
                returns.append(_dec_str(curr / prev - Decimal("1")))
            rows.append(
                {
                    "start": window_dates[t - horizon_days].isoformat(),
                    "end": window_dates[t].isoformat(),
                    "returns": returns,
                }
            )

    if len(rows) < MIN_WINDOWS:
        gaps = "、".join(f"{sym} 缺价 {count} 次" for sym, count in missing.items() if count)
        detail = f"；已剔除 {dropped_count} 段跨缺价窗口" + (f"（{gaps}）" if gaps else "")
        raise PortfolioError(
            422,
            "INSUFFICIENT_HISTORY",
            f"共同有效的历史持有期只有 {len(rows)} 个，至少需要 {MIN_WINDOWS} 个{detail}，暂时算不出结果",
            extra={
                "rows_available": len(rows),
                "min_required": MIN_WINDOWS,
                "dropped_count": dropped_count,
                "missing_by_symbol": dict(missing),
            },
        )

    return {
        "symbols": list(symbols),
        "rows": rows,
        "source": provider.source,
        "adjustment": provider.adjustment,
        "effective_as_of": effective_as_of.isoformat(),
        "dropped_count": dropped_count,
        "missing_by_symbol": dict(missing),
        "names": names,
        "last_close": last_close,
    }


def returns_matrix(
    payload: dict,
    provider: QuoteProvider | None = None,
    environment: str = "local",
) -> dict:
    """接口入参校验并拉取共同收益矩阵；持仓金额不进入本接口。"""
    if not isinstance(payload, dict):
        raise PortfolioError(422, "INVALID_INPUT", "请求格式不对")

    raw_symbols = payload.get("symbols")
    if not isinstance(raw_symbols, list) or not raw_symbols:
        raise PortfolioError(422, "INVALID_INPUT", "请至少提供一个证券代码")
    if len(raw_symbols) > MAX_SYMBOLS:
        raise PortfolioError(422, "INVALID_INPUT", f"最多同时对比 {MAX_SYMBOLS} 个标的")

    symbols: list[str] = []
    seen: set[str] = set()
    for item in raw_symbols:
        sym = _normalize_symbol(item)
        key = _canonical_key(sym)
        if key in seen:
            continue
        seen.add(key)
        symbols.append(sym)

    demo_flags = [s in DEMO_SYMBOLS for s in symbols]
    if any(demo_flags) and not all(demo_flags):
        raise PortfolioError(422, "INVALID_INPUT", "演示数据（DEMO）不能和真实证券混用")
    is_demo = all(demo_flags)
    if is_demo and str(environment or "").strip().lower() in PRODUCTION_ENVS:
        raise PortfolioError(422, "INVALID_INPUT", "当前环境不支持演示数据（DEMO）")

    as_of = payload.get("as_of")
    if not isinstance(as_of, str) or not as_of.strip():
        raise PortfolioError(422, "INVALID_INPUT", "缺少研究截止日")

    horizon = payload.get("horizon_days", 20)
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon not in HORIZONS:
        raise PortfolioError(422, "INVALID_INPUT", "持有天数只能选 5、20 或 60 个交易日")

    selected = provider
    if selected is None:
        try:
            selected = DemoFixtureProvider() if is_demo else TencentProvider()
        except MarketDataUnavailable as exc:
            raise PortfolioError(503, "DATA_UNAVAILABLE", str(exc)) from exc

    result = build_windows(symbols, as_of.strip(), horizon, selected)
    result["horizon_days"] = horizon
    return result


# ---------------------------------------------------------------------------
# 规格第 5.3 节的精确统计与归因参考实现（Fraction 精确运算）
# ---------------------------------------------------------------------------

def _to_fraction(value) -> Fraction:
    if isinstance(value, bool):
        raise ValueError("non-finite loss value")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, float) and not isfinite(value):
        raise ValueError("non-finite loss value")
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError, TypeError) as exc:
        raise ValueError("non-finite loss value") from exc


def tail(losses, pct: int = 5) -> tuple[Fraction, Fraction, list[Fraction]]:
    """精确离散尾部：返回 (VaR, ES, 每行尾部权重)，权重合计为 1。"""
    values = [_to_fraction(z) for z in losses]
    n = len(values)
    if n < MIN_WINDOWS or pct not in TAIL_PCTS:
        raise ValueError("invalid sample or tail percentage")
    h = Fraction(n * pct, 100)
    q = sorted(values, reverse=True)[n * pct // 100]
    g = sum(1 for z in values if z > q)
    e = sum(1 for z in values if z == q)
    if e == 0:
        raise ValueError("invalid tail boundary")
    share = (h - g) / e
    weights = [(1 if z > q else share if z == q else 0) / h for z in values]
    es = sum((u * z for u, z in zip(weights, values)), Fraction(0))
    return q, es, weights


def account(rows_matrix, pct: int = 5) -> tuple[Fraction, list[Fraction]]:
    """账户损失列 ES 与逐项持仓贡献（CES），逐行输入各持仓损失金额。"""
    rows = [[_to_fraction(z) for z in row] for row in rows_matrix]
    if not rows or not rows[0] or any(len(r) != len(rows[0]) for r in rows):
        raise ValueError("invalid dimensions")
    total = [sum(row, Fraction(0)) for row in rows]
    _, es, weights = tail(total, pct)
    ces = [
        sum((u * z for u, z in zip(weights, col)), Fraction(0))
        for col in zip(*rows)
    ]
    return es, ces
