import pytest
from app.regime import MarketRegimeService
from conftest import SAMPLE_B_REQUEST


def test_direction_and_cutoff():
    svc = MarketRegimeService()
    d = svc.get("2026-12-22")["direction_10d"]
    assert d["reference_only"] is True
    assert d["probability"] == pytest.approx(.34623122091323877)
    assert d["base_rate"] == pytest.approx(.5137590861889927)
    assert svc.get("2026-12-22T15:00:00+08:00")["direction_10d"] == svc.get("2026-12-21")["direction_10d"]
    assert svc.get("2026-12-23")["direction_10d"] is None
    assert svc.get("2010-01-01")["direction_10d"] is None


def test_verify_freezes_original_context(env):
    case = env.submit(dict(SAMPLE_B_REQUEST, mode="coverage", chapters=["company", "financials"]))["case_id"]
    resp = env.client.get(f"/api/cases/{case}/versions/V1/investment-view")
    assert resp.status_code == 200
    context = resp.json()
    assert context["extensions"] == {"personal_utility": None, "portfolio_risk": None}
    assert context["market"]["actual_as_of"].startswith("2026-12-17")
    req = dict(SAMPLE_B_REQUEST, reference_report={"case_id": case, "version_id": "V1"})
    wrong = dict(req, as_of="2026-12-22T18:00:00+08:00")
    assert env.client.post("/api/runs", json=wrong).status_code == 422
    result = env.submit(req)
    assert result["run"]["status"] == "succeeded"
    snap = env.store.get_snapshot(result["case_id"], "V1")
    note = next(b for b in snap.blocks if b.block_id == "BLK-MARKET-CONTEXT")
    assert note.meta["investment_view"] == context
    assert not note.evidence_ids
    # 综合判断与量化时机评估进入定稿，而不是只把大盘贴成一条注记
    assert note.title == "量化与时机评估"
    assert "量化环境：" in note.text_template
    assert "时机判断：" in note.text_template
    answer = next(b for b in snap.blocks if b.block_id == "BLK-ANSWER")
    assert answer.title == "综合判断"
    assert "基本面复核" in answer.text_template
    assert "市场与量化环境" in answer.text_template
    assert "时机评估" in answer.text_template
    assert "沪深300" in answer.text_template or "量化数据缺失或滞后" in answer.text_template
