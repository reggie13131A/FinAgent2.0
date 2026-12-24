from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.pipeline import Runtime  # noqa: E402
from app.store import Store  # noqa: E402


@dataclass
class Env:
    client: TestClient
    runtime: Runtime
    store: Store
    settings: Settings

    def wait_run(self, run_id: str, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            res = self.client.get(f"/api/runs/{run_id}")
            assert res.status_code == 200, res.text
            last = res.json()
            if last["status"] in ("succeeded", "failed"):
                return last
            time.sleep(0.05)
        raise AssertionError(f"run {run_id} 未在 {timeout}s 内结束：{last}")

    def submit(self, payload: dict[str, Any], headers: dict[str, str] | None = None, wait: bool = True) -> dict[str, Any]:
        res = self.client.post("/api/runs", json=payload, headers=headers or {})
        assert res.status_code == 202, f"{res.status_code}: {res.text}"
        data = res.json()
        if wait:
            run = self.wait_run(data["run_id"])
            data["run"] = run
        return data

    def version(self, case_id: str, version_id: str) -> dict[str, Any]:
        res = self.client.get(f"/api/cases/{case_id}/versions/{version_id}")
        assert res.status_code == 200, res.text
        return res.json()


def make_env(
    tmp_path: Path,
    quant_port: Any = None,
    search_fail: bool = False,
    researcher_factory: Any = None,
    market_provider: Any = None,
) -> Env:
    settings = Settings(
        llm_provider="none",
        deepseek_api_key="",
        data_dir=tmp_path,
        fixtures_path=PROJECT_ROOT / "fixtures" / "demo_materials.json",
        model_config_id="offline-demo",
    )
    settings.ensure_dirs()
    store = Store(tmp_path / "research.db")
    runtime = Runtime(
        settings=settings,
        store=store,
        quant_port=quant_port,
        search_fail=search_fail,
        researcher_factory=researcher_factory,
    )
    app = create_app(settings=settings, runtime=runtime, market_provider=market_provider)
    client = TestClient(app)
    return Env(client=client, runtime=runtime, store=store, settings=settings)


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return make_env(tmp_path)


SAMPLE_B_REQUEST = {
    "mode": "verify",
    "subject": {"market": "DEMO", "ticker": "DEMO01", "name": "甲公司"},
    "as_of": "2026-12-18T15:00:00+08:00",
    "question": "涨价后简化经营利润能否达到230万元？",
    "material_ids": ["MAT-BASE"],
    "depth": "standard",
    "assumptions": {"price_change": "0.05", "target_profit_cny": "2300000"},
    "quant_requested": False,
}

SAMPLE_A_REQUEST = {
    "mode": "verify",
    "subject": {"market": "DEMO", "ticker": "DEMO02", "name": "乙公司"},
    "as_of": "2026-12-18T15:00:00+08:00",
    "question": "电子布涨价10%后，乙公司利润是否也会增长10%？",
    "material_ids": ["MAT-A-NOTICE", "MAT-A-REPORT"],
    "depth": "standard",
    "assumptions": {},
    "quant_requested": False,
}
