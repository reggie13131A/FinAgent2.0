"""大盘量化数据链与批处理测试：akshare 主源、腾讯补位、冲突拒绝、原子替换。

全部离线：行情/日历用桩函数，引擎用交付包自带夹具。
"""
from __future__ import annotations

import csv
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.adapters.csi300 import (
    Bar,
    Csi300Data,
    FetchResult,
    IndexDataConflict,
    IndexDataUnavailable,
)
from app.config import PROJECT_ROOT, Settings
from app.market_snapshot import (
    SnapshotUpdateError,
    latest_allowed_day,
    resolve_target_day,
    update_market_snapshot,
)
from app.regime import MarketRegimeService

VENDOR = PROJECT_ROOT / "backend" / "vendor"
FIXTURES = VENDOR / "market_engine" / "fixtures"
CST = __import__("app.regime", fromlist=["CST"]).CST


def _bars(start: str, days: int, base: float = 1000.0) -> list[Bar]:
    first = date.fromisoformat(start)
    return [
        Bar(first + timedelta(days=i), base + i, base + i - 10, base + i - 5)
        for i in range(days)
    ]


def _boom(*args, **kwargs):
    raise IndexDataUnavailable("模拟主源故障")


# ---------------------------------------------------------------------------
# 取数：主源 / 补位 / 冲突
# ---------------------------------------------------------------------------


def test_primary_source_is_used_and_cached(tmp_path: Path) -> None:
    bars = _bars("2005-01-04", 10)
    data = Csi300Data(
        tmp_path,
        bars_primary=lambda: bars,
        calendar_primary=lambda: [b.day for b in bars],
        cross_check_days=0,
    )
    result = data.prices(date(2005, 1, 20))
    assert result.source == "akshare"
    assert len(result.values) == 10
    assert data.prices_path.exists()
    assert "date,high,low,close" in data.prices_path.read_text(encoding="utf-8")


def test_tencent_fills_missing_recent_days(tmp_path: Path) -> None:
    cached = _bars("2005-01-04", 5)
    data = Csi300Data(tmp_path, bars_primary=_boom, cross_check_days=0)
    data._write_prices(cached)

    late = [Bar(date(2005, 1, 10), 1100, 1080, 1090), Bar(date(2005, 1, 11), 1110, 1090, 1100)]
    data.bars_fallback = lambda start, end: late
    result = data.prices(date(2005, 1, 11))

    assert result.source == "cache+tencent"
    assert [b.day for b in result.values][-2:] == [date(2005, 1, 10), date(2005, 1, 11)]
    assert any("腾讯补位 2 个交易日" in note for note in result.notes)


def test_conflicting_sources_are_rejected(tmp_path: Path) -> None:
    bars = _bars("2005-01-04", 5)
    data = Csi300Data(
        tmp_path,
        bars_primary=lambda: bars,
        cross_check_days=5,
    )
    # 同一天收盘价偏差 1%，远超 1bp 容差
    skewed = [Bar(b.day, b.high, b.low, b.close * 1.01) for b in bars[-2:]]
    data.bars_fallback = lambda start, end: skewed
    with pytest.raises(IndexDataConflict):
        data.prices(date(2005, 1, 10))


def test_fallback_cannot_replace_2005_warmup(tmp_path: Path) -> None:
    data = Csi300Data(tmp_path, bars_primary=_boom, cross_check_days=0)
    data.bars_fallback = lambda start, end: [Bar(date(2026, 12, 22), 4000, 3900, 3950)]
    with pytest.raises(IndexDataUnavailable) as exc:
        data.prices(date(2026, 12, 22))
    assert "预热" in str(exc.value)


def test_calendar_falls_back_when_primary_fails(tmp_path: Path) -> None:
    data = Csi300Data(tmp_path, calendar_primary=_boom)
    days = [date(2005, 1, 4), date(2005, 1, 5)]
    data.calendar_fallback = lambda end: days
    result = data.calendar(date(2005, 1, 5))
    assert result.source == "tencent"
    assert result.values == days


# ---------------------------------------------------------------------------
# 批处理：目标日、范围校验、原子替换
# ---------------------------------------------------------------------------


def test_latest_allowed_day_respects_18h() -> None:
    assert latest_allowed_day(datetime(2026, 12, 24, 17, 59, tzinfo=CST)) == date(2026, 12, 23)
    assert latest_allowed_day(datetime(2026, 12, 24, 18, 0, tzinfo=CST)) == date(2026, 12, 24)


def test_resolve_target_day_rules() -> None:
    days = [date(2026, 12, 21), date(2026, 12, 22)]
    assert resolve_target_day(days, None, date(2026, 12, 23)) == date(2026, 12, 22)
    assert resolve_target_day(days, "2026-12-21", date(2026, 12, 23)) == date(2026, 12, 21)
    with pytest.raises(SnapshotUpdateError) as future:
        resolve_target_day(days, "2026-12-24", date(2026, 12, 23))
    assert "尚未收盘" in str(future.value)
    with pytest.raises(SnapshotUpdateError):
        resolve_target_day(days, "2026-12-19", date(2026, 12, 23))


class _StubData:
    """用交付包夹具充当行情源，保证批处理可离线跑通。"""

    def __init__(self, prices: Path, calendar: Path) -> None:
        self.prices_csv = prices
        self.calendar_csv = calendar

    def _bars(self) -> list[Bar]:
        out = []
        with self.prices_csv.open(encoding="utf-8", newline="") as fp:
            for row in csv.DictReader(fp):
                out.append(
                    Bar(
                        date.fromisoformat(row["date"]),
                        float(row["high"]),
                        float(row["low"]),
                        float(row["close"]),
                    )
                )
        return out

    def _days(self) -> list[date]:
        with self.calendar_csv.open(encoding="utf-8", newline="") as fp:
            return [date.fromisoformat(row["trade_date"]) for row in csv.DictReader(fp)]

    def prices(self, end: date) -> FetchResult:
        return FetchResult([b for b in self._bars() if b.day <= end], "fixture", [])

    def calendar(self, end: date) -> FetchResult:
        return FetchResult([d for d in self._days() if d <= end], "fixture", [])


def _settings(tmp_path: Path) -> Settings:
    settings = Settings(data_dir=tmp_path)
    settings.ensure_dirs()
    return settings


def test_update_writes_snapshot_matching_golden(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    data = _StubData(FIXTURES / "prices.csv", FIXTURES / "calendar.csv")
    summary = update_market_snapshot(settings, day="2026-12-22", data=data)

    assert summary["ok"] is True
    assert summary["day"] == "2026-12-22"
    assert summary["status"] == "ok"
    assert (summary["trend"], summary["risk_20d"]) == ("震荡", "中")
    assert summary["high_volatility_5d"]["probability"] == pytest.approx(0.09587401039428979)

    produced = Path(summary["snapshot_path"])
    assert produced == settings.market_snapshot_path
    expected = FIXTURES / "expected.csv"
    assert produced.read_text(encoding="utf-8").strip() == expected.read_text(encoding="utf-8").strip()


def test_update_rejects_unclosed_day(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    data = _StubData(FIXTURES / "prices.csv", FIXTURES / "calendar.csv")
    with pytest.raises(SnapshotUpdateError) as exc:
        update_market_snapshot(settings, day="2026-12-24", data=data, now=datetime(2026, 12, 24, 9, 0, tzinfo=CST))
    assert "尚未收盘" in str(exc.value)
    assert not settings.market_snapshot_path.exists()


def test_update_keeps_previous_snapshot_on_failure(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    settings.market_snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    good = _StubData(FIXTURES / "prices.csv", FIXTURES / "calendar.csv")
    update_market_snapshot(settings, day="2026-12-22", data=good)
    before = settings.market_snapshot_path.read_bytes()

    # 日历缺少目标交易日 → 引擎拒绝，旧快照必须原样保留
    class _Short(_StubData):
        def calendar(self, end: date) -> FetchResult:
            days = [d for d in self._days() if d <= end and d != date(2026, 12, 21)]
            return FetchResult(days, "fixture", [])

    with pytest.raises(SnapshotUpdateError):
        update_market_snapshot(settings, day="2026-12-21", data=_Short(FIXTURES / "prices.csv", FIXTURES / "calendar.csv"))
    assert settings.market_snapshot_path.read_bytes() == before


# ---------------------------------------------------------------------------
# 服务侧：运行时优先、快照变化自动重载
# ---------------------------------------------------------------------------


def _tiny_snapshot(path: Path, day: str, vol: float) -> None:
    header = "date,trend,trend_days,ret20,risk,risk_days,v20,low,cut20,cut5,hL,hM,hH,p_high_vol_5d,baseline_5d"
    row = f"{day},震荡,5,0.01,中,3,{vol},0.10,0.20,0.19,0.9,0.08,0.02,0.1,0.2"
    path.write_text(header + "\n" + row + "\n", encoding="utf-8")


def test_service_prefers_runtime_then_baseline(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.csv"
    runtime = tmp_path / "runtime.csv"
    _tiny_snapshot(baseline, "2026-12-01", 0.15)
    service = MarketRegimeService(runtime, baseline)
    assert service.get("2026-12-01")["snapshot"]["snapshot_source"] == "baseline"

    _tiny_snapshot(runtime, "2026-12-02", 0.16)
    assert service.get("2026-12-02")["snapshot"]["snapshot_source"] == "runtime"
    assert service.meta()["available_to"] == "2026-12-02"


def test_service_reloads_when_snapshot_changes(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime.csv"
    _tiny_snapshot(runtime, "2026-12-02", 0.16)
    service = MarketRegimeService(runtime, tmp_path / "missing.csv")
    assert service.meta()["available_to"] == "2026-12-02"

    # 模拟批处理原子替换：内容与修改时间都变化
    _tiny_snapshot(runtime, "2026-12-03", 0.17)
    os.utime(runtime, ns=(1_800_000_000_000_000_000, 1_800_000_000_000_000_000))
    assert service.meta()["available_to"] == "2026-12-03"
    assert service.get("2026-12-03")["status"] == "ok"
