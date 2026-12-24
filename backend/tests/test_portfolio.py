"""第四阶段：单股仓位与风险模拟（T01–T07 后端部分）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from conftest import make_env
from app.adapters.market import MarketDataUnavailable
from app.position import position_limit, simulate_portfolio
from app.risk import SH_TZ, PortfolioError, historical_risk, risk_from_losses


# ---------------------------------------------------------------------------
# T01：风险纯函数（精确离散尾部权重）
# ---------------------------------------------------------------------------

def test_t01_exact_tail_weights():
    r = risk_from_losses([0.20] * 25 + [0.0] * 475)
    assert r["windows"] == 500
    assert r["tail_windows"] == 25
    assert r["var95"] == Decimal("0")
    assert r["es95"] == Decimal("0.20")

    # 501 个窗口：最差 25 个 + 第 26 个样本的 5% 权重，除以 25.05（不能除以 26）
    r2 = risk_from_losses([0.20] * 25 + [0.0] * 476)
    assert r2["windows"] == 501
    assert r2["tail_windows"] == 26
    assert r2["var95"] == 0
    assert r2["es95"] == Decimal(100) / Decimal(501)
    assert abs(r2["es95"] - Decimal("0.1996007984")) < Decimal("1e-10")


def test_t01b_all_equal_losses_not_empty():
    r = risk_from_losses([0.10] * 500)
    assert r["var95"] == Decimal("0.10")
    assert r["es95"] == Decimal("0.10")
    assert r["tail_windows"] == 25


def test_t01c_nonzero_boundary_weight():
    r = risk_from_losses([0.20] * 25 + [0.10] + [0.0] * 475)
    assert r["windows"] == 501
    assert r["tail_windows"] == 26
    assert r["var95"] == Decimal("0.10")
    assert r["es95"] == Decimal("100.1") / Decimal(501)


def test_risk_rejects_insufficient_and_invalid():
    with pytest.raises(ValueError, match="INSUFFICIENT_HISTORY"):
        risk_from_losses([0.1] * 499)
    with pytest.raises(ValueError, match="INVALID_RISK"):
        risk_from_losses([0.0] * 500)
    with pytest.raises(ValueError, match="INVALID_RISK"):
        risk_from_losses(["nan"] * 500)
    with pytest.raises(ValueError, match="INVALID_RISK"):
        risk_from_losses([-0.01] * 500)


# ---------------------------------------------------------------------------
# 测试用行情提供器
# ---------------------------------------------------------------------------

class ListProvider:
    source = "test"
    adjustment = "forward_adjusted"

    def __init__(self, dates, rows, calendar_error=None, quote_error=None):
        self.dates = list(dates)
        self.rows = list(rows)
        self.calendar_error = calendar_error
        self.quote_error = quote_error

    def trading_dates(self, start, end):
        if self.calendar_error:
            raise self.calendar_error
        return [d for d in self.dates if start <= d <= end]

    def daily_closes(self, symbol, start, end):
        if self.quote_error:
            raise self.quote_error
        return [(d, p) for d, p in self.rows if start <= d <= end]


def _dates(n: int, start: date = date(2021, 1, 1)) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def _sawtooth_price(i: int) -> str:
    # 10.00 ~ 14.68 周期波动，正价格且存在正尾部损失
    return format(Decimal("10") + Decimal(i % 37) * Decimal("0.13"), "f")


def _sawtooth_rows(dates: list[date]) -> list[tuple[date, str]]:
    return [(d, _sawtooth_price(i)) for i, d in enumerate(dates)]


NOW = datetime(2026, 12, 23, 10, 0, tzinfo=SH_TZ)


# ---------------------------------------------------------------------------
# T02：窗口数、未来数据隔离、周末回退、缺口对齐
# ---------------------------------------------------------------------------

def test_t02_windows_and_future_data_isolated():
    dates = _dates(1260, start=date(2026, 12, 22) - timedelta(days=1259))
    provider = ListProvider(dates, _sawtooth_rows(dates))
    first = historical_risk("TEST", "2026-12-22", 20, provider, now_dt=NOW)
    assert first["windows"] == 1240
    assert first["tail_windows"] == 62
    assert first["data_through"] == "2026-12-22"
    assert first["overlapping_windows"] is True
    assert first["es95"] >= first["var95"]

    # 追加截止日之后的行情，原结果不变（不得偷看未来）
    later_dates = dates + _dates(5, start=dates[-1] + timedelta(days=1))
    later_provider = ListProvider(later_dates, _sawtooth_rows(later_dates))
    again = historical_risk("TEST", "2026-12-22", 20, later_provider, now_dt=NOW)
    assert again["windows"] == first["windows"]
    assert again["tail_windows"] == first["tail_windows"]
    assert again["var95"] == first["var95"]
    assert again["es95"] == first["es95"]
    assert again["data_through"] == "2026-12-22"


def test_t02_weekend_falls_back_to_last_closed_day():
    dates = _dates(1260, start=date(2026, 12, 22) - timedelta(days=1259))
    rows = _sawtooth_rows(dates)
    provider = ListProvider(dates, rows)
    last = dates[-1]
    saturday = last + timedelta(days=(5 - last.weekday()) % 7 or 7)
    result = historical_risk("TEST", saturday.isoformat(), 20, provider, now_dt=NOW)
    assert result["data_through"] == last.isoformat()


def test_t02_intraday_unclosed_bar_excluded():
    dates = _dates(1260, start=date(2026, 12, 22) - timedelta(days=1259))
    provider = ListProvider(dates, _sawtooth_rows(dates))
    now = datetime(2026, 12, 22, 10, 0, tzinfo=SH_TZ)  # 当日尚未收盘
    result = historical_risk("TEST", "2026-12-22", 20, provider, now_dt=now)
    assert result["data_through"] == "2026-12-21"
    assert result["windows"] == 1239


def test_t02_gap_alignment_discards_crossing_windows():
    dates = _dates(560)
    rows = _sawtooth_rows(dates)
    rows = [row for i, row in enumerate(rows) if i != 100]  # 缺一个报价，不前填
    provider = ListProvider(dates, rows)
    result = historical_risk("TEST", dates[-1].isoformat(), 5, provider, now_dt=NOW)
    # 560 个交易日、H=5 共 555 个窗口，跨越缺失点的 6 个窗口被舍弃
    assert result["windows"] == 549


def test_duplicate_conflict_quote_raises_data_unavailable():
    dates = _dates(600)
    rows = _sawtooth_rows(dates)
    rows.append((dates[10], "999.99"))
    provider = ListProvider(dates, rows)
    with pytest.raises(PortfolioError) as exc:
        historical_risk("TEST", dates[-1].isoformat(), 5, provider, now_dt=NOW)
    assert exc.value.status_code == 503
    assert exc.value.code == "DATA_UNAVAILABLE"


def test_same_duplicate_quote_is_tolerated():
    dates = _dates(600)
    rows = _sawtooth_rows(dates)
    rows.append((dates[10], rows[10][1]))
    provider = ListProvider(dates, rows)
    result = historical_risk("TEST", dates[-1].isoformat(), 5, provider, now_dt=NOW)
    assert result["windows"] == 595


def test_insufficient_history_and_invalid_risk():
    dates = _dates(519)
    provider = ListProvider(dates, _sawtooth_rows(dates))
    with pytest.raises(PortfolioError) as exc:
        historical_risk("TEST", dates[-1].isoformat(), 20, provider, now_dt=NOW)
    assert exc.value.status_code == 422
    assert exc.value.code == "INSUFFICIENT_HISTORY"
    assert "499" in exc.value.message and "500" in exc.value.message

    flat_dates = _dates(600)
    flat = ListProvider(flat_dates, [(d, "10.00") for d in flat_dates])
    with pytest.raises(PortfolioError) as exc2:
        historical_risk("TEST", flat_dates[-1].isoformat(), 20, flat, now_dt=NOW)
    assert exc2.value.status_code == 422
    assert exc2.value.code == "INVALID_RISK"


def test_data_unavailable_on_provider_failure():
    for provider in (
        ListProvider([], [], calendar_error=MarketDataUnavailable("行情超时")),
        ListProvider(_dates(600), [], quote_error=MarketDataUnavailable("行情超时")),
    ):
        with pytest.raises(PortfolioError) as exc:
            historical_risk("TEST", "2026-12-22", 20, provider, now_dt=NOW)
        assert exc.value.status_code == 503
        assert exc.value.code == "DATA_UNAVAILABLE"


# ---------------------------------------------------------------------------
# 工具 B：仓位上限（T03 / T05 / T06 及入参校验）
# ---------------------------------------------------------------------------

def test_t03_position_limit_risk_budget_binding():
    r = position_limit(100000, 3000, Decimal("0.20"))
    assert r["limit_cny"] == 15000
    assert r["limit_weight"] == Decimal("0.15")
    assert r["binding_constraint"] == "risk_budget"
    assert "最坏 5% 的平均亏损不代表最多只会亏这么多" in r["warning"]
    assert "集中" not in r["warning"]


def test_t05_cash_binding_and_concentration_warning():
    r = position_limit(10000, 3000, Decimal("0.20"))
    assert r["limit_cny"] == 10000
    assert r["limit_weight"] == Decimal("1")
    assert r["binding_constraint"] == "cash"
    assert "过于集中" in r["warning"]


def test_t06_floor_and_zero_budget():
    r = position_limit(100000, 2000, Decimal("0.18"))
    assert r["limit_cny"] == 11111
    assert r["binding_constraint"] == "risk_budget"
    r0 = position_limit(100000, 0, Decimal("0.18"))
    assert r0["limit_cny"] == 0
    assert r0["binding_constraint"] == "risk_budget"
    assert r0["limit_weight"] == 0


def test_position_limit_input_validation():
    with pytest.raises(PortfolioError) as e:
        position_limit(0, 0, Decimal("0.2"))
    assert e.value.code == "INVALID_INPUT"
    with pytest.raises(PortfolioError):
        position_limit(1000, 2000, Decimal("0.2"))
    with pytest.raises(PortfolioError):
        position_limit(1000, -1, Decimal("0.2"))
    with pytest.raises(PortfolioError) as e2:
        position_limit(1000, 100, Decimal("0"))
    assert e2.value.code == "INVALID_RISK"


# ---------------------------------------------------------------------------
# 聚合接口：DEMO 夹具与错误码
# ---------------------------------------------------------------------------

def test_simulate_demo_fixture_t03_fixture_values(tmp_path: Path):
    env = make_env(tmp_path)
    res = env.client.post(
        "/api/portfolio/simulate",
        json={"symbol": "DEMO", "as_of": "2026-12-22", "cash_cny": 100000, "budget_cny": 3000, "horizon_days": 20},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["symbol"] == "DEMO"
    assert body["data_through"] == "2026-12-22"
    assert body["source"] == "fixture"
    assert body["adjustment"] == "forward_adjusted"
    assert body["horizon_days"] == 20
    assert body["windows"] == 1240
    assert body["tail_windows"] == 62
    assert body["var95"] == "0.13"
    assert body["es95"] == "0.20"
    assert body["limit_cny"] == 15000
    assert body["limit_weight"] == "0.15"
    assert body["binding_constraint"] == "risk_budget"
    assert "最坏 5% 的平均亏损不代表最多只会亏这么多" in body["warning"]
    assert "20.00%" in body["risk_note"]
    assert body["overlapping_windows"] is True

    # 现有个股研究截止日格式（带时间与时区）同样可用
    res2 = env.client.post(
        "/api/portfolio/simulate",
        json={"symbol": "DEMO01", "as_of": "2026-12-18T15:00:00+08:00", "cash_cny": 100000, "budget_cny": 3000, "horizon_days": 20},
    )
    assert res2.status_code == 200, res2.text
    body2 = res2.json()
    assert body2["data_through"] == "2026-12-18"
    assert body2["es95"] == "0.20"
    assert body2["limit_cny"] == 15000


def test_api_invalid_inputs(tmp_path: Path):
    env = make_env(tmp_path)
    base = {"symbol": "DEMO", "as_of": "2026-12-22", "cash_cny": 100000, "budget_cny": 3000, "horizon_days": 20}
    bad_cases = [
        {**base, "budget_cny": -1},
        {**base, "budget_cny": 100001},
        {**base, "cash_cny": 0},
        {**base, "cash_cny": 1000.5},
        {**base, "horizon_days": 10},
        {**base, "symbol": ""},
        {**base, "symbol": "ABC"},
        {**base, "as_of": "not-a-date"},
        {k: v for k, v in base.items() if k != "budget_cny"},
    ]
    for payload in bad_cases:
        res = env.client.post("/api/portfolio/simulate", json=payload)
        assert res.status_code == 422, (payload, res.text)
        body = res.json()
        assert body["code"] == "INVALID_INPUT"
        assert body["message"]

    res = env.client.post("/api/portfolio/simulate", content=b"not json", headers={"Content-Type": "application/json"})
    assert res.status_code == 422
    assert res.json()["code"] == "INVALID_INPUT"


def test_production_rejects_demo_symbol():
    with pytest.raises(PortfolioError) as exc:
        simulate_portfolio(
            {"symbol": "DEMO", "as_of": "2026-12-22", "cash_cny": 100000, "budget_cny": 3000, "horizon_days": 20},
            environment="production",
        )
    assert exc.value.status_code == 422
    assert exc.value.code == "INVALID_INPUT"


def test_api_error_codes_insufficient_invalid_unavailable(tmp_path: Path):
    base = {"symbol": "DEMO", "as_of": "2026-12-22", "cash_cny": 100000, "budget_cny": 3000, "horizon_days": 20}

    # 499 个有效窗口 → INSUFFICIENT_HISTORY
    dates = _dates(519)
    env = make_env(tmp_path / "insufficient", market_provider=ListProvider(dates, _sawtooth_rows(dates)))
    res = env.client.post("/api/portfolio/simulate", json=base)
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "INSUFFICIENT_HISTORY"
    assert "499" in res.json()["message"]

    # ES=0 → INVALID_RISK
    flat_dates = _dates(600)
    flat = ListProvider(flat_dates, [(d, "10.00") for d in flat_dates])
    env2 = make_env(tmp_path / "invalid", market_provider=flat)
    res2 = env2.client.post("/api/portfolio/simulate", json=base)
    assert res2.status_code == 422, res2.text
    assert res2.json()["code"] == "INVALID_RISK"

    # 行情超时 → DATA_UNAVAILABLE
    failing = ListProvider([], [], calendar_error=MarketDataUnavailable("行情超时"))
    env3 = make_env(tmp_path / "unavailable", market_provider=failing)
    res3 = env3.client.post("/api/portfolio/simulate", json=base)
    assert res3.status_code == 503, res3.text
    assert res3.json()["code"] == "DATA_UNAVAILABLE"
