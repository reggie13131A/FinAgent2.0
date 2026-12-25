"""券商格式 DOCX 导出与 draft API 契约测试。"""
from __future__ import annotations

from docx import Document

from app.formal_render import to_formal_docx
from tests.conftest import SAMPLE_B_REQUEST, make_env


def test_broker_draft_export_uses_formal_renderer(tmp_path):
    env = make_env(tmp_path)
    result = env.submit(SAMPLE_B_REQUEST)
    case_id, version_id = result["case_id"], result["run"]["version_id"]

    response = env.client.post(
        f"/api/cases/{case_id}/versions/{version_id}/export",
        json={"format": "docx", "delivery": "draft"},
    )

    assert response.status_code == 200, response.text
    assert response.headers["x-export-delivery"] == "draft"
    assert response.headers["x-draft-status"] == "draft"
    assert "filename*=" in response.headers["content-disposition"]


def test_formal_renderer_writes_readable_docx(tmp_path):
    env = make_env(tmp_path)
    result = env.submit(SAMPLE_B_REQUEST)
    snap = env.store.get_snapshot(result["case_id"], result["run"]["version_id"])
    path = to_formal_docx(snap, tmp_path / "broker-draft.docx")

    document = Document(str(path))
    text = "\n".join(p.text for p in document.paragraphs)
    assert "核心观点" in text
    assert "风险提示" in text
    assert len(document.sections) >= 1


def test_traceability_accepts_four_digit_source_numbers():
    import importlib.util
    from app.skill24 import skill24_root

    traceability_path = skill24_root() / "scripts" / "traceability.py"
    spec = importlib.util.spec_from_file_location("traceability_four_digit_test", traceability_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.CITE_RE.fullmatch("[S1328]")
    assert module.CITE_RE.fullmatch("[S9999]")


def test_paragraph_split_never_emits_251_chars():
    from app.formal_render import _split_paragraphs

    # 标点正好落在旧实现允许的第 251 个字符。
    text = "甲" * 250 + "。" + "乙" * 50
    parts = _split_paragraphs(text)
    assert all(len(part) <= 250 for part in parts)
    assert "".join(parts) == text


def test_table_of_contents_has_visible_internal_chapter_links(tmp_path):
    env = make_env(tmp_path)
    result = env.submit(SAMPLE_B_REQUEST)
    snap = env.store.get_snapshot(result["case_id"], result["run"]["version_id"])
    path = to_formal_docx(snap, tmp_path / "toc-visible.docx")
    document = Document(str(path))
    visible = "\n".join(p.text for p in document.paragraphs)
    assert "一、公司质地    公司事实与业务结构" in visible
    assert "点击跳转" not in visible
    xml = document.element.xml
    assert 'w:name="toc_company"' in xml
    assert 'TOC \\o "1-2" \\h \\z \\u' in xml
    assert "PAGEREF toc_company" not in xml
    paragraph_xml = next(p for p in xml.split("<w:p>") if 'w:name="toc_company"' in p)
    assert paragraph_xml.find("<w:pPr") < paragraph_xml.find('w:bookmarkStart w:id="1"')


def test_unavailable_forecasts_are_explicitly_labeled(tmp_path):
    env = make_env(tmp_path)
    result = env.submit(SAMPLE_B_REQUEST)
    snap = env.store.get_snapshot(result["case_id"], result["run"]["version_id"])
    path = to_formal_docx(snap, tmp_path / "forecast-unavailable.docx")
    document = Document(str(path))
    cells = [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    text = "\n".join([p.text for p in document.paragraphs] + cells)
    assert "未登记" in text
    assert "历史实际数据与研报论断不替代预测" in text
