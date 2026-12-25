"""Skill 2.4 核心接入测试：快照 → 台账（registry/sources），真实门禁 validate_report.py。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from app.skill24 import (
    build_registry,
    build_sources,
    run_formal_gate,
    skill24_available,
    validator_path,
)
from tests.conftest import SAMPLE_B_REQUEST, make_env


def _snapshot_b(tmp_path):
    env = make_env(tmp_path)
    res = env.submit(SAMPLE_B_REQUEST)
    case_id, version_id = res["case_id"], res["run"]["version_id"]
    snap = env.store.get_snapshot(case_id, version_id)
    return env, case_id, version_id, snap


def test_skill24_package_available():
    assert skill24_available()
    assert validator_path().name == "validate_report.py"


def test_sources_yaml_maps_admitted_evidence(tmp_path):
    env, cid, vid, snap = _snapshot_b(tmp_path)
    sources = build_sources(snap)
    assert len(snap.citation_map) == 8  # 7 条基期证据 + 1 条补证线索证据
    assert len(sources) == len(snap.citation_map)
    first = sources["S1"]
    for key in ("type", "title", "date", "level", "locator", "quote", "url", "cited_at"):
        assert key in first
    assert first["quote"] and first["locator"] and first["date"]
    # DEMO 虚构材料不冒充一手公告
    assert first["type"] == "演示材料（虚构，仅用于离线演示）" and first["level"] == "L4"
    assert all(s["quote"] and s["locator"] and s["date"] for s in sources.values())
    # 定位保留页码/表/单元格信息
    assert any("第 12 页" in s["locator"] for s in sources.values())
    assert any(s["cited_at"] for s in sources.values())


def test_registry_yaml_maps_variables_and_calculations(tmp_path):
    env, cid, vid, snap = _snapshot_b(tmp_path)
    sources = build_sources(snap)
    reg = build_registry(snap, sources)
    assert reg["meta"]["ticker"] == "DEMO:DEMO01"
    assert reg["meta"]["name"] == "甲公司"
    assert reg["meta"]["report_type"] == "公司深度/首次覆盖"
    assert reg["meta"]["registry_version"] == vid
    assert reg["vars"]["VOLUME_UNITS"]["value"] == 1000000
    assert reg["vars"]["VOLUME_UNITS"]["unit"] == "件"
    assert reg["vars"]["VOLUME_UNITS"]["source"] in sources
    assert reg["vars"]["CALC_SCN_PROFIT"]["value"] == 2500000
    assert reg["vars"]["CALC_SCN_PROFIT"]["level"] == "EST"
    assert reg["vars"]["CALC_SCN_PROFIT"]["scenario"] is True
    assert reg["vars"]["PRICE_CHANGE"]["source"] == "用户假设"
    # 未登记三表模型：保持缺失，由 B28 如实阻断，不伪造
    assert "model" not in reg
    yaml.safe_dump(reg, allow_unicode=True)


def test_formal_gate_runs_skill24_validator(tmp_path):
    env, cid, vid, snap = _snapshot_b(tmp_path)
    ws = env.client.post(f"/api/cases/{cid}/versions/{vid}/export", json={"format": "docx", "delivery": "worksheet"})
    assert ws.status_code == 200
    docx_path = tmp_path / "gate.docx"
    docx_path.write_bytes(ws.content)
    out_dir = tmp_path / "gate-out"
    gate = run_formal_gate(snap, docx_path, out_dir)
    assert gate["skill"] == "yanbao-writer" and gate["skill_version"] == "2.4"
    assert gate["validator"] == "validate_report.py"
    assert gate["status"] == "blocked"
    codes = {b["code"] for b in gate["blockers"]}
    # 图表（B26/B27）、表题（B14）与三表模型（B28）已解决；工作底稿用 [E#] 而非 [S#] 仍如实阻断 B01/B25
    assert "B01" in codes, gate["reasons"]
    assert "B28" not in codes, gate["reasons"]
    assert "B26" not in codes, gate["reasons"]
    assert "B27" not in codes, gate["reasons"]
    assert "B14" not in codes, gate["reasons"]
    assert any(r.startswith("[B01]") for r in gate["reasons"])
    assert gate["model"]["status"] == "verified"
    assert any(w["code"] == "B28" for w in gate["warnings"])  # manual 建模记为 WARN，须人工复核
    assert gate["blocker_count"] == len(gate["blockers"])
    assert (out_dir / "registry.yaml").exists()
    assert (out_dir / "sources.yaml").exists()
    reg = yaml.safe_load((out_dir / "registry.yaml").read_text(encoding="utf-8"))
    assert reg["model"]["status"] == "verified" and reg["model"]["tool"] == "manual"
    assert reg["model"]["f9"] == {"bs_balance": True, "cash_to_bs": True, "equity_roll": True}
    assert Path(reg["model"]["workbook"]).exists()
    report = json.loads((out_dir / "gate_report.json").read_text(encoding="utf-8"))
    assert report["blocker"] and "warn" in report and "cover" in report
    # 台账可被 skill 自带的 traceability 加载器读入
    scripts_dir = str(validator_path().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import traceability  # type: ignore

    loaded = traceability.load_sources(str(out_dir / "sources.yaml"))
    assert len(loaded) == len(snap.citation_map)
    assert set(loaded) == {f"S{i}" for i in range(1, len(snap.citation_map) + 1)}
    reg_loaded = yaml.safe_load((out_dir / "registry.yaml").read_text(encoding="utf-8"))
    assert reg_loaded["meta"]["ticker"] == "DEMO:DEMO01" and len(reg_loaded["vars"]) >= 10


def test_formal_export_persists_real_gate_result(tmp_path):
    env, cid, vid, snap = _snapshot_b(tmp_path)
    assert env.version(cid, vid)["audit_status"] == "not_run"
    formal = env.client.post(f"/api/cases/{cid}/versions/{vid}/export", json={"format": "docx", "delivery": "formal"})
    assert formal.status_code == 409
    body = formal.json()
    assert body["audit_status"] == "blocked"
    assert body["gate"]["skill"] == "yanbao-writer" and body["gate"]["skill_version"] == "2.4"
    assert body["gate"]["blocker_count"] >= 1
    assert body["reasons"]
    assert any("B13" in r for r in body["reasons"])
    assert not any(r.startswith("[B28]") for r in body["reasons"])
    assert body["warnings"]
    assert body["gate"]["artifacts"].get("model_workbook")
    # 门禁结果写回快照
    view = env.version(cid, vid)
    assert view["audit_status"] == "blocked"
    assert view["audit_details"] and view["audit_details"][0]["validator"] == "validate_report.py"
    assert view["audit_details"][0]["blockers"]
    assert view["audit_details"][0]["model"]["status"] == "verified"
    # 工作底稿仍可导出，旧版本内容不受影响
    ws = env.client.post(f"/api/cases/{cid}/versions/{vid}/export", json={"format": "docx", "delivery": "worksheet"})
    assert ws.status_code == 200


def test_metric_dictionary_and_ledgers_exist_before_writing(tmp_path):
    env, cid, vid, snap = _snapshot_b(tmp_path)
    folder = env.settings.data_dir / "ledgers" / "RUN-001" / "collect-0"
    locked = yaml.safe_load((folder / "metric_dictionary.yaml").read_text(encoding="utf-8"))
    registry = yaml.safe_load((folder / "registry.yaml").read_text(encoding="utf-8"))
    assert locked["version"] == registry["meta"]["metric_dictionary_version"]
    assert locked["metrics"]["total_assets_cny"]["timing"] == "point_in_time"
    assert registry["vars"]["VOLUME_UNITS"]["period_type"] == "annual"
    assert (folder / "sources.yaml").exists()
