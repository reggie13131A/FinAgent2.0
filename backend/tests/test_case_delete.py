"""档案删除：清理重复/调试档案，运行中的档案拒绝删除。"""
from __future__ import annotations

from tests.conftest import SAMPLE_B_REQUEST


def test_delete_case_removes_versions_runs_evidence(env):
    data = env.submit(SAMPLE_B_REQUEST)
    case_id, run_id = data["case_id"], data["run_id"]
    assert env.client.get(f"/api/cases/{case_id}").status_code == 200

    res = env.client.delete(f"/api/cases/{case_id}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["case_id"] == case_id
    assert body["deleted"]["versions"] >= 1
    assert body["deleted"]["runs"] >= 1
    assert "run_ids" not in body["deleted"]

    assert env.client.get(f"/api/cases/{case_id}").status_code == 404
    assert env.client.get(f"/api/runs/{run_id}").status_code == 404
    assert all(c["case_id"] != case_id for c in env.client.get("/api/cases").json()["cases"])


def test_delete_missing_case_is_404(env):
    res = env.client.delete("/api/cases/CASE-999")
    assert res.status_code == 404


def test_delete_case_with_active_run_is_409(env):
    case_id = env.store.create_case({"market": "DEMO", "ticker": "DEMO01", "name": "甲公司"})
    env.store.create_run(
        run_id="RUN-ACTIVE",
        case_id=case_id,
        mode="verify",
        parent_version_id=None,
        request_payload={"mode": "verify"},
        request_hash="hash",
        idempotency_key="key-active",
    )
    env.store.update_run("RUN-ACTIVE", status="running")
    res = env.client.delete(f"/api/cases/{case_id}")
    assert res.status_code == 409
    assert "运行中" in res.json()["detail"]
    assert env.client.get(f"/api/cases/{case_id}").status_code == 200
