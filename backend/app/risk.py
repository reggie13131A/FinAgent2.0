"""工具 A：historical_risk(symbol, as_of, horizon_days)。

历史模拟法：对最近 1,260 个交易日按交易日历对齐，计算重叠的 H 日简单收益率，
再用精确离散尾部权重估计 VaR95 与 ES95（不使用正态假设、不做年化、不裁剪负损失）。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext

from .adapters.market import InvalidSymbol, MarketDataUnavailable, QuoteProvider

SH_TZ = timezone(timedelta(hours=8))
SESSION_CLOSE = time(15, 0)
WINDOW_DAYS = 1260
MIN_WINDOWS = 500
HORIZONS = (5, 20, 60)


class PortfolioError(Exception):
    """业务错误：status_code + 统一 code/message，供 API 直接序列化。"""

    def __init__(
        self, status_code: int, code: str, message: str, extra: dict | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}


def risk_from_losses(losses) -> dict:
    """课程参考函数：等权经验分布上的精确离散 VaR95 / ES95。"""
    d = [Decimal(str(v)) for v in losses]
    n = len(d)
    if n < MIN_WINDOWS:
        raise ValueError("INSUFFICIENT_HISTORY")
    if any(not v.is_finite() for v in d):
        raise ValueError("INVALID_RISK")
    d.sort(reverse=True)
    q, rem = divmod(n, 20)
    # 将分子分母同时乘 20，避免浮点取整误差；仅当 rem>0 时边界样本参与 ES
    es = (20 * sum(d[:q]) + rem * d[q]) / n
    if not es.is_finite() or es <= 0:
        raise ValueError("INVALID_RISK")
    return {
        "windows": n,
        "tail_windows": q + int(rem > 0),
        "var95": d[q],
        "es95": es,
    }


def _parse_as_of(as_of: str) -> tuple[date, bool]:
    """返回 (截止日, 截止日当天是否已收盘可得)。仅日期视为当日收盘后。"""
    text = str(as_of or "").strip()
    if not text:
        raise PortfolioError(422, "INVALID_INPUT", "缺少研究截止日")
    try:
        if len(text) == 10:
            return date.fromisoformat(text), True
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=SH_TZ)
        dt = dt.astimezone(SH_TZ)
        return dt.date(), dt.time() >= SESSION_CLOSE
    except ValueError as exc:
        raise PortfolioError(422, "INVALID_INPUT", "研究截止日格式不对") from exc


def _same_quote(a: str, b: str) -> bool:
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, ValueError):
        return str(a).strip() == str(b).strip()


def _window_dates(
    calendar: list[date], as_of_date: date, as_of_closed: bool, now_dt: datetime
) -> list[date]:
    """截至研究截止日已收盘且当前已可得的最近 1,260 个交易日。"""
    today = now_dt.date()
    now_closed = now_dt.time() >= SESSION_CLOSE
    allowed: list[date] = []
    for d in calendar:
        if d > as_of_date:
            continue
        if d == as_of_date and not as_of_closed:
            continue
        if d > today:
            continue
        if d == today and not now_closed:
            continue
        allowed.append(d)
    return allowed[-WINDOW_DAYS:]


def _align_closes(
    window_dates: list[date], quote_rows: list[tuple[date, str]]
) -> tuple[list[Decimal | None], date]:
    """按交易日历对齐收盘价：缺报价留空不前填；重复且冲突报错；追溯最近有效行情日。"""
    first, last = window_dates[0], window_dates[-1]
    mapped: dict[date, str] = {}
    for item in quote_rows:
        if not isinstance(item, (tuple, list)) or len(item) < 2:
            continue
        d, raw = item[0], item[1]
        if isinstance(d, datetime):
            d = d.date()
        if not isinstance(d, date) or d < first or d > last:
            continue
        if d in mapped:
            if not _same_quote(mapped[d], raw):
                raise PortfolioError(
                    503, "DATA_UNAVAILABLE", f"{d.isoformat()} 存在重复且冲突的报价"
                )
            continue
        mapped[d] = str(raw)

    aligned: list[Decimal | None] = []
    last_valid: date | None = None
    for d in window_dates:
        raw = mapped.get(d)
        value: Decimal | None = None
        if raw is not None:
            try:
                parsed = Decimal(raw.strip())
                if parsed.is_finite() and parsed > 0:
                    value = parsed
            except (InvalidOperation, ValueError):
                value = None
        if value is not None:
            last_valid = d
        aligned.append(value)
    if last_valid is None:
        raise PortfolioError(503, "DATA_UNAVAILABLE", "这段时间没有可用的收盘价数据，暂时算不了")
    return aligned, last_valid


def historical_risk(
    symbol: str,
    as_of: str,
    horizon_days: int,
    provider: QuoteProvider,
    now_dt: datetime | None = None,
) -> dict:
    if (
        isinstance(horizon_days, bool)
        or not isinstance(horizon_days, int)
        or horizon_days not in HORIZONS
    ):
        raise PortfolioError(422, "INVALID_INPUT", "持有天数只能选 5、20 或 60 个交易日")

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

    try:
        quote_rows = provider.daily_closes(symbol, window_dates[0], window_dates[-1])
    except InvalidSymbol as exc:
        raise PortfolioError(422, "INVALID_INPUT", f"标的代码不合法：{exc}") from exc
    except MarketDataUnavailable as exc:
        raise PortfolioError(503, "DATA_UNAVAILABLE", str(exc)) from exc

    aligned, last_valid = _align_closes(window_dates, quote_rows)

    h = horizon_days
    losses: list[Decimal] = []
    with localcontext() as ctx:
        ctx.prec = 28
        for t in range(h, len(aligned)):
            window = aligned[t - h : t + 1]
            if any(p is None for p in window):
                continue  # 舍弃跨越缺失、非正数或非有限价格的窗口
            prev = aligned[t - h]
            curr = aligned[t]
            r = curr / prev - Decimal("1")  # type: ignore[operator]
            losses.append(-r)  # 损失率：亏损为正，允许收益情景的负损失

    n = len(losses)
    if n < MIN_WINDOWS:
        raise PortfolioError(
            422,
            "INSUFFICIENT_HISTORY",
            f"能用的历史持有期只有 {n} 个，至少需要 {MIN_WINDOWS} 个，暂时算不出参考上限",
        )
    try:
        stats = risk_from_losses(losses)
    except ValueError as exc:
        code = str(exc)
        if code == "INSUFFICIENT_HISTORY":
            raise PortfolioError(
                422,
                "INSUFFICIENT_HISTORY",
                f"能用的历史持有期只有 {n} 个，至少需要 {MIN_WINDOWS} 个，暂时算不出参考上限",
            ) from exc
        raise PortfolioError(
            422, "INVALID_RISK", "根据历史走势算不出有效的亏损幅度，暂时无法给出参考上限"
        ) from exc

    return {
        "symbol": symbol,
        "data_through": last_valid.isoformat(),
        "source": provider.source,
        "adjustment": provider.adjustment,
        "horizon_days": h,
        "windows": stats["windows"],
        "tail_windows": stats["tail_windows"],
        "var95": stats["var95"],
        "es95": stats["es95"],
        "overlapping_windows": True,
    }
