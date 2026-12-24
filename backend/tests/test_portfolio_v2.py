"""第四阶段 V0.2/V0.3：共同收益矩阵、精确尾部权重与归因测试。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from conftest import make_env
from app.adapters.market import InvalidSymbol, MarketDataUnavailable, normalize_symbol
from app.portfolio import account, build_windows, returns_matrix, tail
from app.risk import SH_TZ, PortfolioError

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=SH_TZ)


# ---------------------------------------------------------------------------
# 规格 5.3：可运行的尾部计算与归因测试（逐字对照）
# ---------------------------------------------------------------------------

def test_spec_5_3_tail_and_account_assertions():
    fixture = (
        [(18000, -2000)] * 10
        + [(6000, 6000)] * 15
        + [(3000, 1000)] * 75
        + [(-3000, -2000)] * 300
        + [(0, 0)] * 100
    )
    assert account([(a, 0) for a, b in fixture])[0] == 10800
    assert account(fixture) == (13600, [10800, 2800])
    assert tail([b for a, b in fixture], 20)[1] == 1650
    assert tail([200] * 25 + [100] + [0] * 475)[1] == Fraction(100100, 501)

    ties = [(100, 0)] * 25 + [(0, 100)] * 25 + [(0, 0)] * 450
    assert account(ties) == account(ties[::-1]) == (100, [50, 50])

    swap = [(100, -100)] * 25 + [(0, 80)] * 25 + [(0, 0)] * 450
    assert account([(a, 0) for a, b in swap])[0] == 100
    assert account(swap) == (80, [0, 80])


def test_v02_single_stock_distribution_fixture():
    losses = [6000] * 15 + [1000] * 75 + [0] * 100 + [-1000] * 300 + [-2000] * 10
    assert sum(1 for z in losses if z < 0) == 310
    assert sum(1 for z in losses if z == 0) == 100
    assert sum(1 for z in losses if z > 0) == 90
    avg_loss = Fraction(sum(z for z in losses if z > 0), 90)
    assert avg_loss == Fraction(5500, 3)  # 1,833.33…
    assert sum(1 for z in losses if z >= 4000) == 15
    assert tail(losses, 20)[1] == 1650
    assert tail(losses, 5)[1] == 4000


def test_tail_weights_sum_to_one_and_allow_zero_or_negative_es():
    q, es, w = tail([0] * 500, 5)
    assert q == 0 and es == 0 and sum(w) == 1
    q2, es2, w2 = tail([-10] * 500, 5)
    assert q2 == -10 and es2 == -10 and sum(w2) == 1
    with pytest.raises(ValueError):
        tail([0] * 499, 5)
    with pytest.raises(ValueError):
        tail([0] * 500, 15)


# ---------------------------------------------------------------------------
# 多标的测试行情提供器
# ---------------------------------------------------------------------------

class MultiProvider:
    source = "test"
    adjustment = "forward_adjusted"

    def __init__(self, dates, prices_by_symbol, names=None):
        # prices_by_symbol: {symbol: [(date, price_str), ...]}
        self.dates = list(dates)
        self.prices = {k: list(v) for k, v in prices_by_symbol.items()}
        self._names = names or {}

    def trading_dates(self, start, end):
        return [d for d in self.dates if start <= d <= end]

    def daily_closes(self, symbol, start, end):
        return [(d, p) for d, p in self.prices[symbol] if start <= d <= end]

    def names(self, symbols):
        return {s: self._names[s] for s in symbols if s in self._names}


def _dates(n: int, start: date = date(2026, 12, 22) - timedelta(days=1259)) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def _price_series(dates, base: str, step: str):
    base_d, step_d = Decimal(base), Decimal(step)
    return [(d, format(base_d + step_d * (i % 41), "f")) for i, d in enumerate(dates)]


# ---------------------------------------------------------------------------
# build_windows / returns_matrix
# ---------------------------------------------------------------------------

def test_build_windows_multi_symbol_alignment_and_returns():
    dates = _dates(1260)
    a = _price_series(dates, "10", "0.17")
    b = _price_series(dates, "20", "0.29")
    provider = MultiProvider(dates, {"600176": a, "510300": b}, names={"600176": "中国巨石", "510300": "沪深300ETF"})
    res = build_windows(["600176", "510300"], dates[-1].isoformat(), 20, provider, now_dt=NOW)
    assert res["symbols"] == ["600176", "510300"]
    assert len(res["rows"]) == 1240
    assert res["dropped_count"] == 0
    assert res["missing_by_symbol"] == {"600176": 0, "510300": 0}
    assert res["effective_as_of"] == dates[-1].isoformat()
    assert res["names"] == {"600176": "中国巨石", "510300": "沪深300ETF"}
    for k, row in enumerate(res["rows"]):
        t = k + 20
        assert row["start"] == dates[t - 20].isoformat()
        assert row["end"] == dates[t].isoformat()
        assert len(row["returns"]) == 2
        for i, series in enumerate((a, b)):
            expected = Decimal(series[t][1]) / Decimal(series[t - 20][1]) - Decimal("1")
            assert abs(Decimal(row["returns"][i]) - expected) < Decimal("1e-20")


def test_build_windows_gap_drops_affected_rows_and_counts_per_symbol():
    dates = _dates(1260)
    a = _price_series(dates, "10", "0.17")
    b = [row for i, row in enumerate(_price_series(dates, "20", "0.29")) if i != 100]
    provider = MultiProvider(dates, {"A": a, "B": b})
    res = build_windows(["A", "B"], dates[-1].isoformat(), 20, provider, now_dt=NOW)
    # 缺失 1 个报价只影响跨过它的 21 个 20 日窗口，不删除证券
    assert res["symbols"] == ["A", "B"]
    assert res["dropped_count"] == 21
    assert res["missing_by_symbol"] == {"A": 0, "B": 21}
    assert len(res["rows"]) == 1240 - 21
    ends = [row["end"] for row in res["rows"]]
    assert dates[100].isoformat() not in ends
    # 每一行仍然对齐同一对起止日期
    assert all(len(row["returns"]) == 2 for row in res["rows"])


def test_build_windows_insufficient_history_has_gap_stats():
    dates = _dates(519)
    provider = MultiProvider(
        dates, {"A": _price_series(dates, "10", "0.17"), "B": _price_series(dates, "20", "0.29")}
    )
    with pytest.raises(PortfolioError) as exc:
        build_windows(["A", "B"], dates[-1].isoformat(), 20, provider, now_dt=NOW)
    err = exc.value
    assert err.status_code == 422
    assert err.code == "INSUFFICIENT_HISTORY"
    assert err.extra["rows_available"] == 499
    assert err.extra["min_required"] == 500
    assert err.extra["dropped_count"] == 0


def test_build_windows_conflict_and_provider_errors():
    dates = _dates(600)
    a = _price_series(dates, "10", "0.17")
    conflicted = a + [(dates[10], "999.99")]
    provider = MultiProvider(dates, {"A": conflicted})
    with pytest.raises(PortfolioError) as exc:
        build_windows(["A"], dates[-1].isoformat(), 5, provider, now_dt=NOW)
    assert exc.value.status_code == 503
    assert exc.value.code == "DATA_UNAVAILABLE"

    class Failing(MultiProvider):
        def daily_closes(self, symbol, start, end):
            raise MarketDataUnavailable("行情服务不可用")

    with pytest.raises(PortfolioError) as exc2:
        build_windows(["A"], dates[-1].isoformat(), 5, Failing(dates, {"A": a}), now_dt=NOW)
    assert exc2.value.status_code == 503
    assert exc2.value.code == "DATA_UNAVAILABLE"


def test_normalize_symbol_supports_a_share_and_etf():
    assert normalize_symbol("600176") == "sh600176"
    assert normalize_symbol("000001") == "sz000001"
    assert normalize_symbol("510300") == "sh510300"
    assert normalize_symbol("159915") == "sz159915"
    assert normalize_symbol("830799") == "bj830799"
    assert normalize_symbol("SH600176") == "sh600176"
    for bad in ("200001", "ABC", "12345"):
        with pytest.raises(InvalidSymbol):
            normalize_symbol(bad)


def test_returns_matrix_validation_and_dedupe():
    dates = _dates(600)
    provider = MultiProvider(dates, {"600176": _price_series(dates, "10", "0.17")})
    res = returns_matrix(
        {"symbols": ["600176", "SH600176"], "as_of": dates[-1].isoformat(), "horizon_days": 5},
        provider=provider,
    )
    assert res["symbols"] == ["600176"]
    assert len(res["rows"]) == 595
    with pytest.raises(PortfolioError) as exc:
        returns_matrix({"symbols": ["600176", "DEMO"], "as_of": "2026-12-22"}, provider=provider)
    assert exc.value.code == "INVALID_INPUT"
    with pytest.raises(PortfolioError):
        returns_matrix({"symbols": [], "as_of": "2026-12-22"}, provider=provider)
    with pytest.raises(PortfolioError):
        returns_matrix({"symbols": ["ABC"], "as_of": "2026-12-22"}, provider=provider)
    with pytest.raises(PortfolioError):
        returns_matrix({"symbols": ["600176"], "as_of": "2026-12-22", "horizon_days": 10}, provider=provider)


# ---------------------------------------------------------------------------
# API：/api/portfolio/returns
# ---------------------------------------------------------------------------

def test_api_returns_demo_contract(tmp_path: Path):
    env = make_env(tmp_path)
    res = env.client.post(
        "/api/portfolio/returns",
        json={"symbols": ["DEMO01", "DEMO02", "DEMO01"], "as_of": "2026-12-22", "horizon_days": 20},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["symbols"] == ["DEMO01", "DEMO02"]
    assert body["source"] == "fixture"
    assert body["adjustment"] == "forward_adjusted"
    assert body["effective_as_of"] == "2026-12-22"
    assert body["horizon_days"] == 20
    assert body["dropped_count"] == 0
    assert body["missing_by_symbol"] == {"DEMO01": 0, "DEMO02": 0}
    assert len(body["rows"]) == 1240
    assert body["names"]["DEMO01"]
    row = body["rows"][0]
    assert set(row.keys()) == {"start", "end", "returns"}
    assert len(row["returns"]) == 2
    assert all(isinstance(x, str) for x in row["returns"])
    # 第一行是 20 日窗口，DEMO 夹具第 1 个窗口损失 20%（收益 -0.2）
    assert Decimal(row["returns"][0]) == Decimal("-0.2")


def test_api_returns_errors_and_extra_fields(tmp_path: Path):
    base = {"symbols": ["DEMO"], "as_of": "2026-12-22", "horizon_days": 20}
    env = make_env(tmp_path / "a")
    bad_cases = [
        {**base, "symbols": []},
        {**base, "symbols": "DEMO"},
        {**base, "symbols": ["ABC"]},
        {**base, "symbols": ["DEMO", "600176"]},
        {**base, "horizon_days": 10},
        {**base, "as_of": "not-a-date"},
        {k: v for k, v in base.items() if k != "as_of"},
    ]
    for payload in bad_cases:
        res = env.client.post("/api/portfolio/returns", json=payload)
        assert res.status_code == 422, (payload, res.text)
        assert res.json()["code"] == "INVALID_INPUT"
        assert res.json()["message"]

    res = env.client.post(
        "/api/portfolio/returns", content=b"not json", headers={"Content-Type": "application/json"}
    )
    assert res.status_code == 422
    assert res.json()["code"] == "INVALID_INPUT"

    # 样本不足：返回实际行数、最低要求与缺口统计
    dates = _dates(519)
    provider = MultiProvider(dates, {"DEMO": _price_series(dates, "10", "0.17")})
    env2 = make_env(tmp_path / "b", market_provider=provider)
    res2 = env2.client.post("/api/portfolio/returns", json=base)
    assert res2.status_code == 422, res2.text
    body2 = res2.json()
    assert body2["code"] == "INSUFFICIENT_HISTORY"
    assert body2["rows_available"] == 499
    assert body2["min_required"] == 500
    assert body2["dropped_count"] == 0
    assert body2["missing_by_symbol"] == {"DEMO": 0}

    # 行情失败
    class Failing(MultiProvider):
        def daily_closes(self, symbol, start, end):
            raise MarketDataUnavailable("行情超时")

    env3 = make_env(tmp_path / "c", market_provider=Failing(dates, {"DEMO": []}))
    res3 = env3.client.post("/api/portfolio/returns", json=base)
    assert res3.status_code == 503
    assert res3.json()["code"] == "DATA_UNAVAILABLE"


def test_production_rejects_demo_returns():
    with pytest.raises(PortfolioError) as exc:
        returns_matrix(
            {"symbols": ["DEMO"], "as_of": "2026-12-22", "horizon_days": 20},
            environment="production",
        )
    assert exc.value.status_code == 422
    assert exc.value.code == "INVALID_INPUT"
