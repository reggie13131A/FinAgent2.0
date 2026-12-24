"""大盘量化（沪深300 历史回放）联调测试：交付包契约 + 适配层语义 + API。"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import PROJECT_ROOT, Settings
from app.regime import (
    DISPLAY_NOTICE,
    MarketRegimeService,
    RegimeInvalidInput,
    RegimeUnavailable,
)

SNAPSHOT = PROJECT_ROOT / "backend" / "vendor" / "market_regime" / "snapshot" / "market_v3.csv"


@pytest.fixture(scope="module")
def service() -> MarketRegimeService:
    return MarketRegimeService(SNAPSHOT)


def test_snapshot_meta_matches_delivery(service: MarketRegimeService) -> None:
    meta = service.meta()
    assert meta["index"] == "000300"
    assert meta["mode"] == "historical_replay"
    assert meta["validation_status"] == "diagnostic_only"
    assert meta["available_from"] == "2016-01-04"
    assert meta["available_to"] == "2026-12-22"
    assert meta["trading_days"] == 2665


def test_ok_snapshot_keeps_delivery_values(service: MarketRegimeService) -> None:
    result = service.get("2026-12-22")
    assert result["status"] == "ok"
    assert result["actual_as_of"] == "2026-12-22T18:00:00+08:00"
    assert result["fallback_used"] is False
    assert result["current_interpretation_allowed"] is True
    assert (result["trend"], result["trend_days"]) == ("震荡", 18)
    assert (result["risk_20d"], result["risk_days"]) == ("中", 15)
    assert result["volatility_20d_ann"] == pytest.approx(0.17956023890639336)
    assert result["volatility_boundaries"] == pytest.approx([0.10935492061702277, 0.19105677297771548])
    high_vol = result["high_volatility_5d"]
    assert high_vol["probability"] == pytest.approx(0.09587401039428979)
    assert high_vol["historical_rate"] == pytest.approx(0.19455337690631808)
    assert high_vol["threshold_ann"] == pytest.approx(0.1996989289445825)
    assert result["hmm"]["low_mid_high"] == pytest.approx([0.938645867901888, 0.06096678988181556, 0.0003873422162964662])
    assert result["hmm"]["state"] == "低"
    assert result["hmm"]["uncertain"] is False


def test_cutoff_uses_previous_day_before_18(service: MarketRegimeService) -> None:
    before_close = service.get("2026-12-22T17:59:59+08:00")
    # 18 点前只用前一日及更早：requested_as_of 已体现该规则，不属于日历回退
    assert before_close["requested_as_of"] == "2026-12-21"
    assert before_close["actual_as_of"] == "2026-12-21T18:00:00+08:00"
    assert before_close["fallback_used"] is False
    # 北京 18 点后与 ISO UTC 表示等价
    assert service.get("2026-12-22T18:00:00+08:00")["actual_as_of"] == "2026-12-22T18:00:00+08:00"
    assert service.get("2026-12-22T10:00:00Z")["actual_as_of"] == "2026-12-22T18:00:00+08:00"


def test_non_trading_day_falls_back_and_is_flagged(service: MarketRegimeService) -> None:
    sunday = service.get("2026-12-20")
    assert sunday["status"] == "ok"
    assert sunday["requested_as_of"] == "2026-12-20"
    assert sunday["actual_as_of"] == "2026-12-18T18:00:00+08:00"
    assert sunday["fallback_used"] is True


def test_stale_stops_current_interpretation(service: MarketRegimeService) -> None:
    stale = service.get("2026-12-23")
    assert stale["status"] == "stale"
    assert stale["actual_as_of"] == "2026-12-22T18:00:00+08:00"
    assert stale["current_interpretation_allowed"] is False
    assert stale["trend"] == "震荡"


def test_before_first_record_returns_no_data(service: MarketRegimeService) -> None:
    empty = service.get("2015-12-31")
    assert empty["status"] == "no_data"
    assert empty["actual_as_of"] is None
    assert empty["current_interpretation_allowed"] is False
    assert empty["trend"] is None
    assert empty["high_volatility_5d"] is None


def test_invalid_or_missing_as_of_is_rejected(service: MarketRegimeService) -> None:
    with pytest.raises(RegimeInvalidInput):
        service.get(None)
    with pytest.raises(RegimeInvalidInput):
        service.get("   ")
    with pytest.raises(RegimeInvalidInput):
        service.get("2026-02-30")
    with pytest.raises(RegimeInvalidInput):
        service.get("not-a-date")


def test_missing_snapshot_raises_unavailable(tmp_path: Path) -> None:
    with pytest.raises(RegimeUnavailable):
        MarketRegimeService(tmp_path / "nope.csv", tmp_path / "nope-base.csv").get("2026-12-22")


def test_missing_runtime_falls_back_to_baseline(tmp_path: Path) -> None:
    service = MarketRegimeService(tmp_path / "not-yet-updated.csv", SNAPSHOT)
    result = service.get("2026-12-22")
    assert result["status"] == "ok"
    assert result["snapshot"]["snapshot_source"] == "baseline"


def test_display_guard_is_attached(service: MarketRegimeService) -> None:
    result = service.get("2026-12-22")
    assert result["display_notice"] == DISPLAY_NOTICE
    assert "不得展示为跌幅" in result["display_notice"]
    assert "direction" not in result
    # 波动概率不是方向概率：结果中不提供看涨/看跌结论字段
    assert {"up_probability", "down_probability", "signal"} & set(result) == set()


def _client(tmp_path: Path, service: MarketRegimeService) -> TestClient:
    settings = Settings(data_dir=tmp_path)
    settings.ensure_dirs()
    return TestClient(create_app(settings=settings, regime_service=service))


def test_api_returns_contract(tmp_path: Path, service: MarketRegimeService) -> None:
    client = _client(tmp_path, service)
    res = client.get("/api/market/regime", params={"as_of": "2026-12-22"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "ok"
    assert body["trend"] == "震荡"
    assert body["actual_as_of"] == "2026-12-22T18:00:00+08:00"
    assert body["snapshot"]["trading_days"] == 2665


def test_api_maps_input_errors(tmp_path: Path, service: MarketRegimeService) -> None:
    client = _client(tmp_path, service)
    missing = client.get("/api/market/regime")
    assert missing.status_code == 422
    assert missing.json()["code"] == "INVALID_INPUT"
    bad = client.get("/api/market/regime", params={"as_of": "2026-02-30"})
    assert bad.status_code == 422
    assert bad.json()["code"] == "INVALID_INPUT"


def test_api_maps_snapshot_failure(tmp_path: Path) -> None:
    client = _client(tmp_path, MarketRegimeService(tmp_path / "missing.csv", tmp_path / "missing-base.csv"))
    res = client.get("/api/market/regime", params={"as_of": "2026-12-22"})
    assert res.status_code == 503
    assert res.json()["code"] == "DATA_UNAVAILABLE"


# ---------------------------------------------------------------------------
# 历史分位
# ---------------------------------------------------------------------------


def test_history_percentiles_within_window(service: MarketRegimeService) -> None:
    result = service.history("2026-12-22", 250)
    assert result["status"] == "ok"
    assert result["window"] == 250
    assert len(result["points"]) == 250
    assert result["points"][-1]["date"] == "2026-12-22"
    assert result["to"] == "2026-12-22"
    for key in ("volatility_pressure", "high_volatility_prob", "return20"):
        assert 0.0 <= result["percentiles"][key] <= 1.0
    latest = service.get("2026-12-22")
    assert result["latest"]["volatility_20d_ann"] == pytest.approx(latest["volatility_20d_ann"])
    assert result["reference"]["volatility_median"] <= result["reference"]["volatility_p80"]


def test_history_window_is_clipped_to_available(service: MarketRegimeService) -> None:
    result = service.history("2016-01-04", 250)
    assert result["window"] == 1
    assert result["from"] == "2016-01-04"


def test_history_rejects_bad_window(service: MarketRegimeService) -> None:
    with pytest.raises(RegimeInvalidInput):
        service.history("2026-12-22", 5)
    with pytest.raises(RegimeInvalidInput):
        service.history("2026-12-22", 5000)


def test_history_requires_as_of(service: MarketRegimeService) -> None:
    with pytest.raises(RegimeInvalidInput):
        service.history(None)


def test_history_api_returns_series(tmp_path: Path) -> None:
    client = _client(tmp_path, MarketRegimeService(SNAPSHOT))
    res = client.get("/api/market/regime/history", params={"as_of": "2026-12-22", "window": 60})
    assert res.status_code == 200
    payload = res.json()
    assert payload["window"] == 60
    assert len(payload["points"]) == 60
    assert payload["notice"]

    bad = client.get("/api/market/regime/history", params={"as_of": "2026-12-22", "window": 3})
    assert bad.status_code == 422
