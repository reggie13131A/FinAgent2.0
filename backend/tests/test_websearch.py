"""卖方研报与公开检索的离线测试：数据转换、准入字段与失败降级。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.adapters.websearch import BochaSearch, WebSearchUnavailable
from app.data_layer import DataRecord
from app.research import data_records_to_domain

CN_TZ = timezone(timedelta(hours=8))


def _report(day: str, org: str, title: str, hash_hex: str) -> DataRecord:
    disclosed = datetime.fromisoformat(f"{day}T23:59:59+08:00")
    return DataRecord(
        record_id=f"AK-{hash_hex}",
        provider="akshare",
        dataset="research_report",
        symbol="600176",
        period=day,
        metric="research_report",
        label=title,
        text=f"{day} 研报：{org}《{title}》，评级 增持（来源：东方财富研报库）。",
        disclosed_at=disclosed,
        available_at=disclosed,
        url="https://pdf.dfcfw.com/pdf/x.pdf",
        locator={"table": "研报列表", "field": "报告名称", "period": day},
        raw_hash=hash_hex,
        fetched_at=datetime.now(CN_TZ),
    )


def test_research_report_becomes_its_own_source_and_evidence() -> None:
    brief = SimpleNamespace(subject=SimpleNamespace(name="中国巨石", ticker="600176"))
    records = [
        _report("2026-11-19", "华龙证券", "事件点评报告", "AAAA11112222"),
        _report("2026-11-05", "中信证券", "三季报点评", "BBBB33334444"),
    ]
    sources, evidences, variables = data_records_to_domain(records, brief)
    assert len(sources) == 2 and len(evidences) == 2
    assert {s.doc_type for s in sources} == {"research_report"}
    assert all(e.evidence_id.startswith("EVD-AK-600176-RPT-2026") for e in evidences)
    assert variables == []
    assert all(e.available_at.tzinfo is not None for e in evidences)


def test_bocha_requires_key() -> None:
    with pytest.raises(WebSearchUnavailable):
        BochaSearch("").search("电子布 涨价")


def test_bocha_parses_web_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "code": 200,
                "data": {
                    "webPages": {
                        "value": [
                            {
                                "name": "电子布价格上调",
                                "url": "https://example.com/a",
                                "summary": "多家厂商上调电子布报价",
                                "siteName": "示例财经",
                                "datePublished": "2026-12-01T09:00:00+08:00",
                            },
                            {"name": "", "url": "https://example.com/b"},
                        ]
                    }
                },
            }

    monkeypatch.setattr("app.adapters.websearch.requests.post", lambda *a, **k: _Response())
    results = BochaSearch("key").search("电子布", count=5)
    assert len(results) == 1
    item = results[0]
    assert item["kind"] == "clue"
    assert item["published_at"] == "2026-12-01"
    assert item["url"] == "https://example.com/a"


def test_bocha_maps_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Response:
        status_code = 429
        reason = "Too Many Requests"

        @staticmethod
        def json():
            return {}

    monkeypatch.setattr("app.adapters.websearch.requests.post", lambda *a, **k: _Response())
    with pytest.raises(WebSearchUnavailable):
        BochaSearch("key").search("电子布")
