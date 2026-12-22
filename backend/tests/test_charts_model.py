"""图表生成（skill charts）与三表模型（skill shortcut_model verify）接入测试。"""
from __future__ import annotations

import io
import re

import openpyxl
from docx import Document

from app.render import to_docx
from app.skill24 import run_formal_gate
from app.skill_charts import generate_charts
from app.skill_model import build_and_verify_model, compute_three_statements, extract_inputs
from tests.conftest import SAMPLE_A_REQUEST, SAMPLE_B_REQUEST, make_env


def _run(tmp_path, request):
    env = make_env(tmp_path)
    res = env.submit(request)
    case_id, version_id = res["case_id"], res["run"]["version_id"]
    snap = env.store.get_snapshot(case_id, version_id)
    return env, case_id, version_id, snap


def test_charts_generated_and_embedded_in_docx(tmp_path):
    env, cid, vid, snap = _run(tmp_path, SAMPLE_B_REQUEST)
    charts = generate_charts(snap, tmp_path / "figs")
    kinds = [c["kind"] for c in charts]
    assert len(charts) == 6
    assert {"donut", "waterfall", "heatmap", "sparkline", "bar"} <= set(kinds)
    for chart in charts:
        assert chart["path"].endswith(".png") and (tmp_path / "figs" / chart["path"].split("\\")[-1].split("/")[-1]).exists()
        assert chart["caption"] and chart["source"]
    captions = " ".join(c["caption"] for c in charts)
    for keyword in ("柱状图", "环形图", "瀑布图", "热力图", "迷你图"):
        assert keyword in captions
    chapters = {c["chapter"] for c in charts}
    assert any("公司质地" in ch for ch in chapters)
    assert any("财务" in ch for ch in chapters)
    assert any("结论" in ch for ch in chapters)

    docx_path = to_docx(snap, tmp_path / "charts.docx")
    doc = Document(str(docx_path))
    assert len(doc.inline_shapes) == 6
    texts = [p.text for p in doc.paragraphs]
    fig_lines = [t for t in texts if re.match(r"^图\s*\d+\s", t)]
    assert len(fig_lines) == 6
    assert [int(re.match(r"^图\s*(\d+)", t).group(1)) for t in fig_lines] == [1, 2, 3, 4, 5, 6]
    for line in fig_lines:
        idx = texts.index(line)
        assert texts[idx + 1].startswith("资料来源：")


def test_three_statement_model_built_and_verified(tmp_path):
    env, cid, vid, snap = _run(tmp_path, SAMPLE_B_REQUEST)
    inputs = extract_inputs(snap)
    assert inputs["volume_wan"] == 100.0 and inputs["price"] == 10.0 and inputs["price_change"] == 0.05
    vals = compute_three_statements(inputs)
    assert vals["gross"] == [200.0, 250.0, 250.0]  # 与样本 B 情景经营利润 250 万元一致
    assert all(abs(x) < 1e-9 for x in vals["balance"])

    res = build_and_verify_model(snap, tmp_path / "models")
    assert res["status"] == "verified", res.get("reason")
    model = res["model"]
    assert model["tool"] == "manual" and model["status"] == "verified"
    assert model["sheets"] == ["Assumptions", "PL", "BS", "CF", "Checks"]
    assert model["f9"] == {"bs_balance": True, "cash_to_bs": True, "equity_roll": True}
    assert model["review"]["formula_driven"] is True
    assert model["review"]["interest_on_debt_and_cash"] is True
    assert model["review"]["reviewer"]

    wb_path = model["workbook"]
    wb_f = openpyxl.load_workbook(wb_path, data_only=False)
    wb_v = openpyxl.load_workbook(wb_path, data_only=True)
    # 预测单元格是公式，且缓存值可回读
    assert wb_f["PL"]["D4"].data_type == "f"
    assert wb_v["PL"]["D4"].value == 1050
    assert wb_v["PL"]["D6"].value == 250
    assert wb_v["BS"]["D13"].value == 0  # 平衡检查
    assert abs(wb_v["CF"]["D15"].value - wb_v["BS"]["D4"].value) < 1e-6  # 期末现金=货币资金
    assert abs(wb_v["Checks"]["D6"].value) < 1e-6  # 未分配利润滚动


def test_revenue_only_case_skips_model_and_still_blocks_b28(tmp_path):
    env, cid, vid, snap = _run(tmp_path, SAMPLE_A_REQUEST)
    assert extract_inputs(snap) is None
    res = build_and_verify_model(snap, tmp_path / "models")
    assert res["status"] == "skipped" and "不伪造模型" in res["reason"]

    charts = generate_charts(snap, tmp_path / "figs")
    assert len(charts) == 5
    assert {"donut", "heatmap", "sparkline", "bar"} <= {c["kind"] for c in charts}
    docx_path = to_docx(snap, tmp_path / "a.docx")
    gate = run_formal_gate(snap, docx_path, tmp_path / "gate-out")
    codes = {b["code"] for b in gate["blockers"]}
    assert gate["model"]["status"] == "skipped"
    assert "B28" in codes  # 缺利润表基础变量，三表模型如实缺失
    assert "B26" not in codes and "B27" not in codes
