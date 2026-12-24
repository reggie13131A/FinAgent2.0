"""行情适配器：腾讯财经公开前复权日线 + DEMO 本地夹具。

只提供日线收盘价与交易日历，不做复权换算之外的处理；
窗口对齐、缺失与冲突判定由 risk.py 负责。
"""
from __future__ import annotations

import json
import urllib.request
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Protocol

PROJECT_ROOT = Path(__file__).resolve().parents[3]
TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q="
DEMO_DATES_PATH = PROJECT_ROOT / "fixtures" / "demo_market_dates.json"
DEMO_NAMES = {
    "DEMO": "演示股票",
    "DEMO01": "演示股票甲",
    "DEMO02": "演示股票乙",
}


class MarketDataUnavailable(Exception):
    """行情缺失、冲突或服务异常（映射 503 DATA_UNAVAILABLE）。"""


class InvalidSymbol(Exception):
    """标的代码格式不合法（映射 422 INVALID_INPUT）。"""


class QuoteProvider(Protocol):
    source: str
    adjustment: str

    def trading_dates(self, start: date, end: date) -> list[date]:  # pragma: no cover - 协议定义
        ...

    def daily_closes(self, symbol: str, start: date, end: date) -> list[tuple[date, str]]:  # pragma: no cover - 协议定义
        ...


def normalize_symbol(symbol: str) -> str:
    """把 A 股 / 场内 ETF 代码规范为腾讯接口使用的 sh/sz/bj 前缀代码。"""
    s = symbol.strip().upper()
    if len(s) == 8 and s[:2] in ("SH", "SZ", "BJ") and s[2:].isdigit():
        return s.lower()
    if s.isdigit() and len(s) == 6:
        if s[0] in ("6", "9", "5"):  # 沪市股票、B 股、ETF/场内基金
            return f"sh{s}"
        if s[0] in ("0", "3", "1"):  # 深市股票、创业板、ETF/场内基金
            return f"sz{s}"
        if s[0] in ("4", "8"):  # 北交所
            return f"bj{s}"
    raise InvalidSymbol(symbol)


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _same_quote(a: str, b: str) -> bool:
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, ValueError):
        return str(a).strip() == str(b).strip()


class TencentProvider:
    """腾讯财经公开行情接口：个股前复权日线（qfq），指数日线用作交易日历。"""

    source = "tencent"
    adjustment = "forward_adjusted"

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout

    def _fetch(self, code: str, start: date, end: date, count: int, qfq: bool) -> list[list]:
        kind = "qfq" if qfq else ""
        url = (
            f"{TENCENT_KLINE_URL}?param={code},day,{start.isoformat()},{end.isoformat()},{count},{kind}"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # 超时、连接失败、非 JSON 等统一视为行情服务异常
            raise MarketDataUnavailable(f"行情服务不可用：{type(exc).__name__}: {exc}") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        node = data.get(code) if isinstance(data, dict) else None
        if not isinstance(node, dict):
            raise MarketDataUnavailable(f"行情服务未返回 {code} 的数据")
        arr = node.get("qfqday") if qfq else None
        if arr is None:
            arr = node.get("day")
        if not isinstance(arr, list):
            return []
        return [row for row in arr if isinstance(row, list) and len(row) >= 3]

    def trading_dates(self, start: date, end: date) -> list[date]:
        rows = self._fetch("sh000001", start, end, 2000, False)
        dates = {d for d in (_parse_date(str(row[0])) for row in rows) if d is not None and start <= d <= end}
        if not dates:
            raise MarketDataUnavailable("无法获取交易日历")
        return sorted(dates)

    def daily_closes(self, symbol: str, start: date, end: date) -> list[tuple[date, str]]:
        code = normalize_symbol(symbol)
        rows: dict[date, str] = {}
        cursor = end
        for _ in range(12):
            if cursor < start:
                break
            arr = self._fetch(code, start, cursor, 800, True)
            if not arr:
                break
            chunk_dates: list[date] = []
            added = 0
            for row in arr:
                d = _parse_date(str(row[0]))
                if d is None or d < start or d > end:
                    continue
                close = str(row[2]).strip()
                chunk_dates.append(d)
                if d in rows:
                    if not _same_quote(rows[d], close):
                        raise MarketDataUnavailable(f"{symbol} 在 {d.isoformat()} 存在重复且冲突的报价")
                    continue
                rows[d] = close
                added += 1
            if not chunk_dates or added == 0:
                break
            earliest = min(chunk_dates)
            if earliest <= start:
                break
            cursor = earliest - timedelta(days=1)
        if not rows:
            raise MarketDataUnavailable(f"{symbol} 在所选区间没有可用行情")
        return [(d, rows[d]) for d in sorted(rows)]

    def names(self, symbols: list[str]) -> dict[str, str]:
        """批量取证券简称；失败时返回空映射，不影响主行情请求。"""
        codes: list[tuple[str, str]] = []
        for symbol in symbols:
            try:
                codes.append((symbol, normalize_symbol(symbol)))
            except InvalidSymbol:
                continue
        result: dict[str, str] = {}
        for i in range(0, len(codes), 50):
            batch = codes[i : i + 50]
            query = ",".join(code for _, code in batch)
            req = urllib.request.Request(TENCENT_QUOTE_URL + query, headers={"User-Agent": "Mozilla/5.0"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    text = resp.read().decode("gbk", errors="replace")
            except Exception:
                continue
            for line in text.split(";"):
                line = line.strip()
                if not line.startswith("v_"):
                    continue
                head, _, rest = line.partition("=")
                key = head[2:].strip()
                parts = rest.strip().strip('"').split("~")
                if len(parts) > 1 and parts[1].strip():
                    for symbol, code in batch:
                        if code == key:
                            result[symbol] = parts[1].strip()
        return result


class DemoFixtureProvider:
    """DEMO 本地夹具：日期轴来自真实交易日历，收盘价为确定性合成数据。

    合成规则使默认 1,260 日 / 20 日窗口下：最差 62 个窗口损失率均为 20%，
    第 63 个为 13%，其余为 0，从而复现演示数值（ES95=0.20、VaR95=0.13）。
    仅用于本地模拟，生产环境在 position.py 中被拒绝。
    """

    source = "fixture"
    adjustment = "forward_adjusted"
    DEMO_SYMBOLS = ("DEMO", "DEMO01", "DEMO02")

    def __init__(self, dates_path: Path | None = None) -> None:
        path = dates_path or DEMO_DATES_PATH
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            self._dates = sorted(d for d in (date.fromisoformat(x) for x in payload["dates"]))
        except Exception as exc:
            raise MarketDataUnavailable(f"DEMO 行情夹具不可用：{exc}") from exc

    @classmethod
    def supports(cls, symbol: str) -> bool:
        return symbol.strip().upper() in cls.DEMO_SYMBOLS

    def trading_dates(self, start: date, end: date) -> list[date]:
        return [d for d in self._dates if start <= d <= end]

    @staticmethod
    def _build_closes(n: int) -> list[Decimal]:
        chain = 20
        base = Decimal("10")
        loss_by_step: dict[tuple[int, int], Decimal] = {}
        for k in range(62):
            loss_by_step[(k % chain, k // chain + 1)] = Decimal("0.20")
        loss_by_step[(2, 4)] = Decimal("0.13")
        prices = [base] * n
        for c in range(chain):
            price = base
            step = 1
            while step * chain + c < n:
                loss = loss_by_step.get((c, step), Decimal("0"))
                price = (price * (Decimal("1") - loss)).quantize(Decimal("0.0001"))
                prices[step * chain + c] = price
                step += 1
        return prices

    def daily_closes(self, symbol: str, start: date, end: date) -> list[tuple[date, str]]:
        if not self.supports(symbol):
            raise MarketDataUnavailable(f"DEMO 夹具不支持标的 {symbol}")
        dates = self.trading_dates(start, end)
        prices = self._build_closes(len(dates))
        return [(d, format(p, "f")) for d, p in zip(dates, prices)]

    def names(self, symbols: list[str]) -> dict[str, str]:
        return {s: DEMO_NAMES.get(s.strip().upper(), s) for s in symbols if self.supports(s)}
