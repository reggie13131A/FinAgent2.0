"""每日快照自动更新：配置项与 health 暴露的状态。"""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings


def test_settings_have_daily_update_window() -> None:
    settings = Settings()
    assert settings.market_update_hour == 18
    assert settings.market_update_minute == 5
    assert isinstance(settings.market_auto_update, bool)


def test_health_reports_market_update_state(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, market_auto_update=False)
    settings.ensure_dirs()
    client = TestClient(create_app(settings=settings))
    state = client.get("/api/health").json()["market_update"]
    assert state["auto"] is False
    assert state["at"] == "18:05"
    assert state["last_run"] is None
    assert state["last_error"] is None
