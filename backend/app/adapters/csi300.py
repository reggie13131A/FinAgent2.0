"""沪深300 指数行情与交易日历：akshare 主源 + 腾讯补位与交叉校验。

设计原则：
- akshare（新浪指数日线）覆盖 2002 年至今，是历史全量的权威来源；
- 腾讯指数日线只能回溯到 2005-04-08，不足以独立满足引擎的 2005-01-04 预热，
  因此只做“近期补位”和“交叉校验”，不冒充全量；
- 两者在重叠日收盘价不一致时抛冲突，绝不静默择一，避免污染已发布快照。
"""
from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Protocol

INDEX_CODE_SINA = "sh000300"
INDEX_NAME = "沪深300"
TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
CROSS_CHECK_TOLERANCE = 1e-4  # 收盘价相对偏差上限（约 1bp）
FIRST_WARMUP_DAY = date(2005, 1, 4)


class IndexDataUnavailable(Exception):
    """主源与补位都无法提供可用数据。"""


class IndexDataConflict(IndexDataUnavailable):
    """两个来源在重叠日口径冲突，拒绝生成快照。"""


@dataclass
class Bar:
    day: date
    high: float
    low: float
    close: float


@dataclass
class FetchResult:
    values: list
    source: str
    notes: list[str] = field(default_factory=list)


class BarsProvider(Protocol):
    def __call__(self) -> list[Bar]:  # pragma: no cover - 协议定义
        ...


class CalendarProvider(Protocol):
    def __call__(self) -> list[date]:  # pragma: no cover - 协议定义
        ...


# ---------------------------------------------------------------------------
# akshare（主源）
# ---------------------------------------------------------------------------


def akshare_index_bars(symbol: str = INDEX_CODE_SINA) -> list[Bar]:
    import akshare as ak

    frame = ak.index_zh_daily_sina(symbol=symbol)
    bars: dict[date, Bar] = {}
    for row in frame.itertuples(index=False):
        day = _as_date(getattr(row, "date", None))
        if day is None:
            continue
        high, low, close = float(row.high), float(row.low), float(row.close)
        if not (high > 0 and low > 0 and close > 0) or not (low <= close <= high):
            raise IndexDataUnavailable(f"akshare 返回非法行情：{day}")
        bars[day] = Bar(day, high, low, close)
    if not bars:
        raise IndexDataUnavailable("akshare 未返回沪深300 行情")
    return [bars[d] for d in sorted(bars)]


def akshare_trade_calendar() -> list[date]:
    import akshare as ak

    frame = ak.calendar_trade_date_hist_sina()
    days = {d for d in (_as_date(v) for v in frame["trade_date"]) if d is not None}
    if not days:
        raise IndexDataUnavailable("akshare 未返回交易日历")
    return sorted(days)


# ---------------------------------------------------------------------------
# 腾讯（补位与交叉校验）
# ---------------------------------------------------------------------------


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def tencent_index_bars(
    start: date = FIRST_WARMUP_DAY,
    end: date | None = None,
    code: str = INDEX_CODE_SINA,
    timeout: float = 20.0,
    max_chunks: int = 16,
) -> list[Bar]:
    """腾讯指数日线；接口单次最多 800 根，从末尾向前翻页。"""
    cursor = (end or date.today()).isoformat()
    rows: dict[date, Bar] = {}
    for _ in range(max_chunks):
        url = f"{TENCENT_KLINE_URL}?param={code},day,{start.isoformat()},{cursor},800,qfq"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise IndexDataUnavailable(f"腾讯指数行情不可用：{type(exc).__name__}: {exc}") from exc
        node = (payload.get("data") or {}).get(code) or {}
        arr = node.get("qfqday") if isinstance(node.get("qfqday"), list) else node.get("day")
        if not isinstance(arr, list) or not arr:
            break
        added = 0
        for item in arr:
            if not isinstance(item, list) or len(item) < 5:
                continue
            day = _as_date(item[0])
            if day is None or day < start:
                continue
            try:
                close, high, low = float(item[2]), float(item[3]), float(item[4])
            except (TypeError, ValueError):
                continue
            if day not in rows:
                rows[day] = Bar(day, high, low, close)
                added += 1
        earliest = min((b.day for b in rows.values()), default=None)
        if added == 0 or earliest is None or earliest <= start:
            break
        cursor = (earliest - timedelta(days=1)).isoformat()
    if not rows:
        raise IndexDataUnavailable("腾讯未返回沪深300 行情")
    return [rows[d] for d in sorted(rows)]


def tencent_trade_calendar(start: date = FIRST_WARMUP_DAY, end: date | None = None) -> list[date]:
    """用上证指数日线日期作为交易日历的补位来源。"""
    bars = tencent_index_bars(start=start, end=end, code="sh000001")
    return [bar.day for bar in bars]


# ---------------------------------------------------------------------------
# 组合：主源 + 补位 + 交叉校验 + 本地缓存
# ---------------------------------------------------------------------------


class Csi300Data:
    """沪深300 行情与日历的取数入口，结果落本地缓存以便断网续用。"""

    def __init__(
        self,
        cache_dir: Path | str,
        bars_primary: Callable[[], list[Bar]] = akshare_index_bars,
        calendar_primary: Callable[[], list[date]] = akshare_trade_calendar,
        bars_fallback: Callable[..., list[Bar]] = tencent_index_bars,
        calendar_fallback: Callable[..., list[date]] = tencent_trade_calendar,
        cross_check_days: int = 5,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.bars_primary = bars_primary
        self.calendar_primary = calendar_primary
        self.bars_fallback = bars_fallback
        self.calendar_fallback = calendar_fallback
        self.cross_check_days = cross_check_days

    @property
    def prices_path(self) -> Path:
        return self.cache_dir / "csi300_prices.csv"

    @property
    def calendar_path(self) -> Path:
        return self.cache_dir / "trade_calendar.csv"

    # -- 缓存 ---------------------------------------------------------------
    def _read_prices(self) -> list[Bar]:
        path = self.prices_path
        if not path.exists():
            return []
        out: dict[date, Bar] = {}
        for line in path.read_text(encoding="utf-8").splitlines()[1:]:
            parts = line.split(",")
            if len(parts) < 4:
                continue
            day = _as_date(parts[0])
            if day is None:
                continue
            out[day] = Bar(day, float(parts[1]), float(parts[2]), float(parts[3]))
        return [out[d] for d in sorted(out)]

    def _write_prices(self, bars: list[Bar]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        lines = ["date,high,low,close"] + [f"{b.day.isoformat()},{b.high},{b.low},{b.close}" for b in bars]
        self.prices_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _read_calendar(self) -> list[date]:
        path = self.calendar_path
        if not path.exists():
            return []
        days = {d for d in (_as_date(line) for line in path.read_text(encoding="utf-8").splitlines()[1:]) if d}
        return sorted(days)

    def _write_calendar(self, days: list[date]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        lines = ["trade_date"] + [d.isoformat() for d in days]
        self.calendar_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # -- 行情 ---------------------------------------------------------------
    def prices(self, end: date) -> FetchResult:
        notes: list[str] = []
        cached = self._read_prices()
        primary: list[Bar] | None = None
        try:
            primary = self.bars_primary()
        except Exception as exc:
            notes.append(f"akshare 行情失败：{type(exc).__name__}: {exc}")

        if primary:
            bars = [b for b in primary if b.day <= end]
            if cached:
                notes.append("已用 akshare 全量覆盖本地缓存")
            self._cross_check(bars, end, notes)
        else:
            # 补位：缓存 + 腾讯近期缺失段
            bars = [b for b in cached if b.day <= end]
            try:
                tail = self.bars_fallback(start=self._missing_start(bars), end=end)
                merged = {b.day: b for b in bars}
                for bar in tail:
                    if bar.day <= end and bar.day not in merged:
                        merged[bar.day] = bar
                filled = sum(1 for b in tail if b.day not in {x.day for x in bars})
                bars = [merged[d] for d in sorted(merged)]
                notes.append(f"akshare 不可用，腾讯补位 {filled} 个交易日")
            except Exception as exc:
                notes.append(f"腾讯补位失败：{type(exc).__name__}: {exc}")

        if not bars:
            raise IndexDataUnavailable("无可用的沪深300 行情（akshare 与腾讯均失败且无本地缓存）")
        if bars[0].day > FIRST_WARMUP_DAY:
            raise IndexDataUnavailable(
                f"行情起点 {bars[0].day} 晚于预热日 {FIRST_WARMUP_DAY}，无法计算完整因子"
            )
        sources = "akshare" if primary else "cache+tencent"
        self._write_prices(bars)
        return FetchResult([b for b in bars], sources, notes)

    def _missing_start(self, bars: list[Bar]) -> date:
        last = bars[-1].day if bars else FIRST_WARMUP_DAY
        return max(FIRST_WARMUP_DAY, last - timedelta(days=30))

    def _cross_check(self, bars: list[Bar], end: date, notes: list[str]) -> None:
        """与腾讯比对最近若干交易日收盘价，冲突即拒绝。"""
        if self.cross_check_days <= 0 or not bars:
            return
        window_start = max(bars[0].day, end - timedelta(days=self.cross_check_days * 3))
        try:
            peer = self.bars_fallback(start=window_start, end=end)
        except Exception as exc:
            notes.append(f"交叉校验跳过（腾讯不可用）：{type(exc).__name__}")
            return
        mine = {b.day: b.close for b in bars if b.day >= window_start}
        compared = 0
        for bar in peer:
            ref = mine.get(bar.day)
            if ref is None or ref <= 0:
                continue
            compared += 1
            if abs(bar.close - ref) / ref > CROSS_CHECK_TOLERANCE:
                raise IndexDataConflict(
                    f"{bar.day} 收盘价冲突：akshare {ref:.3f} vs 腾讯 {bar.close:.3f}"
                )
        if compared:
            notes.append(f"交叉校验通过（{compared} 个交易日收盘价一致）")
        else:
            notes.append("交叉校验无重叠交易日")

    # -- 日历 ---------------------------------------------------------------
    def calendar(self, end: date) -> FetchResult:
        notes: list[str] = []
        cached = self._read_calendar()
        days: list[date] = []
        source = ""
        try:
            days = [d for d in self.calendar_primary() if d <= end]
            source = "akshare"
        except Exception as exc:
            notes.append(f"akshare 日历失败：{type(exc).__name__}: {exc}")
            days = [d for d in cached if d <= end]
            if days:
                source = "cache"
            else:
                try:
                    days = [d for d in self.calendar_fallback(end=end) if d <= end]
                    source = "tencent"
                    notes.append("交易日历由腾讯上证指数日期补位")
                except Exception as exc2:
                    notes.append(f"腾讯日历补位失败：{type(exc2).__name__}: {exc2}")
        if not days:
            raise IndexDataUnavailable("无可用的交易日历")
        if days[0] > FIRST_WARMUP_DAY:
            raise IndexDataUnavailable(f"日历起点 {days[0]} 晚于预热日 {FIRST_WARMUP_DAY}")
        self._write_calendar(days)
        return FetchResult(days, source, notes)


def write_engine_inputs(cache_dir: Path, bars: list[Bar], days: list[date]) -> tuple[Path, Path]:
    """把行情与日历写成引擎要求的 CSV（date,high,low,close / trade_date）。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    prices = cache_dir / "engine_prices.csv"
    calendar = cache_dir / "engine_calendar.csv"
    prices.write_text(
        "\n".join(["date,high,low,close"] + [f"{b.day.isoformat()},{b.high},{b.low},{b.close}" for b in bars]) + "\n",
        encoding="utf-8",
    )
    calendar.write_text("\n".join(["trade_date"] + [d.isoformat() for d in days]) + "\n", encoding="utf-8")
    return prices, calendar
