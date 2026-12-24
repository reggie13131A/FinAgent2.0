"""数据层测试：标准记录、TTL 缓存、抓取留痕与准入门禁衔接。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.data_layer import DataRecord, DataService, DataUnavailable
from app.domain.schemas import Subject
from app.research import Toolbox, data_records_to_domain
from app.store import Store

TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=TZ)


def make_record(**over):
    base = dict(
        record_id="AK-TEST0001",
        provider="fake",
        dataset="financial_income",
        symbol="600176",
        period="2025-12-31",
        metric="TOTAL_OPERATE_INCOME",
        label="营业总收入",
        value="18881000000",
        unit="元",
        variable_key="total_revenue_cny",
        text="2025-12-31 利润表：营业总收入为 18881000000 元，约合 188.81 亿元，披露日期 2026-03-20。",
        disclosed_at=datetime(2026, 3, 20, 23, 59, 59, tzinfo=TZ),
        available_at=datetime(2026, 3, 20, 23, 59, 59, tzinfo=TZ),
        time_assumption="披露日期仅有日期，按当日日终作为可知时点",
        url="https://example.com/fin",
        locator={"table": "利润表", "field": "TOTAL_OPERATE_INCOME", "period": "2025-12-31"},
        raw_hash="H1",
        fetched_at=NOW,
    )
    base.update(over)
    return DataRecord(**base)


class FakeProvider:
    source = "fake"

    def __init__(self, records=None, error=None):
        self.records = records if records is not None else [make_record()]
        self.error = error
        self.calls = 0

    def financials(self, symbol, periods=4):
        self.calls += 1
        if self.error:
            raise DataUnavailable(self.error)
        return self.records

    def announcements(self, symbol, start, end):
        self.calls += 1
        return []


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data.db")


def test_fetch_persists_records_and_cache(store):
    provider = FakeProvider()
    svc = DataService(store, provider=provider, ttl_hours=12)
    first = svc.financials("600176")
    assert len(first) == 1 and first[0].value == "18881000000"
    assert provider.calls == 1
    assert store.last_fetch("financials", "600176", '{"periods": 4}') is not None

    second = svc.financials("600176")
    assert provider.calls == 1, "TTL 内应命中缓存，不再调用数据源"
    assert second[0].record_id == first[0].record_id

    third = svc.financials("600176", refresh=True)
    assert provider.calls == 2, "refresh=True 强制重新抓取"
    assert len(third) == 1
    log = store.query("SELECT * FROM fetch_log")
    assert [r["status"] for r in log] == ["ok", "ok"]
    assert log[0]["record_count"] == 1


def test_overlapping_period_queries_keep_independent_cache_members(store):
    provider = FakeProvider()
    svc = DataService(store, provider=provider, ttl_hours=12)

    svc.financials("600176", periods=4)
    svc.financials("600176", periods=8)  # 同一 record_id 也属于新的参数集合
    cached = svc.financials("600176", periods=4)

    assert provider.calls == 2, "较宽区间不得覆盖较窄区间的缓存成员"
    assert len(cached) == 1
    assert store.query("SELECT COUNT(*) AS n FROM fetch_log")[0]["n"] == 2


def test_fetch_failure_logged(store):
    provider = FakeProvider(error="东财接口超时")
    svc = DataService(store, provider=provider)
    with pytest.raises(DataUnavailable):
        svc.financials("600176")
    log = store.query("SELECT * FROM fetch_log")
    assert len(log) == 1 and log[0]["status"] == "error" and "超时" in log[0]["error"]


def make_toolbox(store, market="CN"):
    brief = SimpleNamespace(
        subject=Subject(market=market, ticker="600176", name="中国巨石"),
        as_of=datetime(2026, 12, 24, 23, 59, tzinfo=TZ),
    )
    return Toolbox(
        store=store,
        run_id="RUN-T1",
        case_id="CASE-T1",
        brief=brief,
        budget_id="B-T1",
        admitted=[],
        candidates=[],
        variables=[],
        sources_by_id={},
        data_service=None,
    )


def test_ingest_records_admits_and_builds_variables(store):
    tb = make_toolbox(store)
    result = tb._ingest_records([make_record()])
    assert result["admitted"] == 1 and result["rejected"] == 0
    assert result["items"][0]["evidence_id"] == "EVD-AK-600176-20251231-I01"
    ev = tb.admitted["EVD-AK-600176-20251231-I01"]
    assert ev.company == "600176" and ev.admission_status == "admitted"
    assert ev.locator.field == "TOTAL_OPERATE_INCOME"
    assert tb.variables[0].variable_key == "total_revenue_cny"
    assert tb.variables[0].value == Decimal("18881000000")
    assert tb.variables[0].period_type == "annual"
    # 落库可回查
    saved = store.get_evidence("EVD-AK-600176-20251231-I01", case_id="CASE-T1")
    assert saved["status"] == "admitted"


def test_ingest_rejects_record_without_disclosure_date(store):
    tb = make_toolbox(store)
    rec = make_record(record_id="AK-TEST0002", disclosed_at=None, time_assumption="披露日期未知")
    result = tb._ingest_records([rec])
    assert result["admitted"] == 0 and result["rejected"] == 1
    assert any("披露日期" in r for r in result["rejected_reasons"])


def test_ingest_respects_as_of(store):
    tb = make_toolbox(store)
    tb.brief.as_of = datetime(2026, 1, 1, 0, 0, tzinfo=TZ)  # 截止日早于披露日
    result = tb._ingest_records([make_record()])
    assert result["admitted"] == 0
    assert any("当时不可知" in r for r in result["rejected_reasons"])


def test_fetch_financials_rejects_demo_subject(store):
    tb = make_toolbox(store, market="DEMO")
    tb.brief.subject = Subject(market="DEMO", ticker="DEMO01", name="甲公司")
    out = tb.fetch_financials()
    assert "DEMO" in out["error"]


def test_toolbox_reuses_identical_fetch_without_extra_budget(store):
    class CountingService:
        def __init__(self):
            self.calls = 0

        def financials(self, symbol, periods=4):
            self.calls += 1
            return [make_record()]

    store.create_budget("B-T1", "RUN-T1", 2, 8)
    service = CountingService()
    tb = make_toolbox(store)
    tb.data_service = service

    first = tb.fetch_financials(periods=4)
    second = tb.fetch_financials(periods=4)

    assert first == second
    assert service.calls == 1
    assert store.get_budget("B-T1")["used_retrieval_calls"] == 1


def test_announcement_without_date_has_no_fabricated_disclosure_time():
    from app.adapters.fundamentals import AkshareFundamentals

    class Frame:
        empty = False

        def to_dict(self, orient):
            return [{"公告标题": "未注明日期的公告", "公告时间": None, "公告链接": "https://example.com/ann"}]

    class FakeAk:
        def stock_zh_a_disclosure_report_cninfo(self, **kwargs):
            return Frame()

    records = AkshareFundamentals(ak_module=FakeAk()).announcements("600176", NOW.date(), NOW.date())
    assert records[0].available_at is not None
    assert records[0].disclosed_at is None
    assert "抓取时间" in records[0].time_assumption


def test_announcement_evidence_id_is_readable_and_stable(store):
    brief = make_toolbox(store).brief
    record = make_record(
        record_id="AK-ANN000001",
        dataset="announcement",
        period="2026-12-24",
        metric="announcement",
        label="股东大会决议公告",
        value=None,
        unit="",
        variable_key=None,
        text="2026-12-24 公告：股东大会决议公告。",
        raw_hash="ABCDEF123456",
    )
    _, first, _ = data_records_to_domain([record], brief)
    _, second, _ = data_records_to_domain([record], brief)
    assert first[0].evidence_id == "EVD-AK-600176-ANN-20261224-ABCDEF"
    assert second[0].evidence_id == first[0].evidence_id


def test_announcements_use_record_level_availability(store):
    def announcement(record_id, day, disclosed, raw_hash):
        available = datetime.fromisoformat(f"{day}T23:59:59+08:00") if disclosed else NOW
        return make_record(
            record_id=record_id,
            dataset="announcement",
            period=day,
            metric="announcement",
            label=f"公告 {record_id}",
            value=None,
            unit="",
            variable_key=None,
            text=f"{day} 公告：{record_id}。",
            disclosed_at=available if disclosed else None,
            available_at=available,
            raw_hash=raw_hash,
        )

    tb = make_toolbox(store)
    tb.brief.as_of = datetime(2026, 12, 21, 23, 59, 59, tzinfo=TZ)
    result = tb._ingest_records([
        announcement("AK-OLD", "2026-12-20", True, "AAAAAA000001"),
        announcement("AK-FUTURE", "2026-12-24", True, "BBBBBB000001"),
        announcement("AK-UNKNOWN", "2026-12-20", False, "CCCCCC000001"),
    ])

    assert result["admitted"] == 1
    assert result["items"][0]["evidence_id"] == "EVD-AK-600176-ANN-20261220-AAAAAA"
    assert result["rejected"] == 2
    assert any("当时不可知" in reason for reason in result["rejected_reasons"])
    assert any("缺少披露日期" in reason for reason in result["rejected_reasons"])
    admitted = next(iter(tb.admitted.values()))
    assert "当日日终" in admitted.source_version_note


def announcement_row(number, title, day):
    dt = datetime.fromisoformat(day).replace(tzinfo=TZ)
    return make_record(record_id=f"AK-{number}", raw_hash=str(number), period=day,
        dataset="announcement", label=title, text=title, metric="announcement",
        variable_key=None, value=None, disclosed_at=dt, available_at=dt,
        url=f"http://www.cninfo.com.cn/new/disclosure/detail?stockCode=600176&announcementId={number}")


def test_coverage_individual_pdf_sources_and_pagination(store, monkeypatch):
    from app.adapters import cninfo

    rows = [announcement_row(1200001, "中国巨石2025年年度报告", "2026-03-20"),
            announcement_row(1200002, "中国巨石2026年半年度报告", "2026-08-21"),
            announcement_row(1200003, "中国巨石2026年第三季度报告", "2026-10-20"),
            announcement_row(1200004, "公告", "2026-12-12"),
            announcement_row(1200005, "未来公告", "2026-12-26"),
            announcement_row(1200006, "中国巨石2025年年度报告摘要", "2026-03-20")]
    provider = FakeProvider()
    provider.announcements = lambda *args: rows
    service = DataService(store, provider)
    body = "正文\n" * 700 + "\f\f第3页经营数据 关键产品销量"
    monkeypatch.setattr(cninfo, "download", lambda url: url.encode())
    monkeypatch.setattr(cninfo, "_parse_pdf", lambda data: body)
    records, errors = service.coverage_announcements("600176", NOW)
    assert not errors and len(records) == 4
    tb = make_toolbox(store)
    tb._ingest_records(records)
    assert len(tb.sources_by_id) == len({s.url for s in tb.sources_by_id.values()}) == 4
    page = tb.search_sources("正文")
    assert page["next_offset"] == 10
    more = tb.search_sources("正文", offset=page["next_offset"])
    assert more["hits"] and not set(x["evidence_id"] for x in page["hits"]).intersection(
        x["evidence_id"] for x in more["hits"])
    hits = tb.search_sources("关键产品销量")["hits"]
    assert len(hits) == 4 and all(h["page"] == 3 for h in hits)
    last = tb.read_evidence(hits[0]["evidence_id"])
    assert "next_id" not in last
    assert tb.read_evidence(last["previous_id"])["next_id"] == last["evidence_id"]
    for ev in tb.admitted.values():
        if ev.locator.page:
            start, end = ev.locator.span
            assert tb.sources_by_id[ev.source_id].text_body[start:end] == ev.quote
    monkeypatch.setattr(cninfo, "download", lambda url: pytest.fail("缓存命中不应重复下载"))
    assert service.coverage_announcements("600176", NOW)[1] == []
    tb._ingest_records(rows[:1])
    assert all(s.file_fingerprint and s.text_body for s in tb.sources_by_id.values())


def test_cninfo_refuses_script_and_untrusted_link(monkeypatch):
    from app.adapters import cninfo
    r = announcement_row(123456, "公告", "2026-10-20")
    assert cninfo.pdf_url(r).endswith("/2026-10-20/123456.PDF")
    with pytest.raises(ValueError):
        cninfo.pdf_url(r.model_copy(update={"url": "https://example.org/?announcementId=123456"}))

    class Response:
        status_code = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def iter_content(self, size):
            yield b"<script>not a PDF</script>"

    monkeypatch.setattr(cninfo.requests, "get", lambda *args, **kw: Response())
    with pytest.raises(ValueError, match="PDF"):
        cninfo.download(cninfo.pdf_url(r))


def test_upload_pdf_after_line_60_and_page_boundaries(monkeypatch, tmp_path):
    import pypdf
    from app.adapters.materials import parse_material
    from app.pipeline import _upload_records

    pages = [SimpleNamespace(extract_text=lambda: "表格行\n" * 160),
             SimpleNamespace(extract_text=lambda: "合并利润表\n末行数据")]
    monkeypatch.setattr(pypdf, "PdfReader", lambda stream: SimpleNamespace(pages=pages))
    mat = parse_material("报表.pdf", b"%PDF-test", tmp_path)
    rt = SimpleNamespace(store=SimpleNamespace(get_material=lambda mid: mat))
    source, evidence, _ = _upload_records(rt, mat["material_id"], SimpleNamespace(subject=SimpleNamespace(ticker="600176")))
    assert evidence[-1].locator.page == 2 and "末行数据" in evidence[-1].quote
    assert "".join(e.quote for e in evidence) == source.text_body.replace("\f", "")


def test_local_cached_and_task_budget(store):
    from app.research import BudgetExceeded
    tb = make_toolbox(store)
    store.create_budget(tb.budget_id, tb.run_id, 6, 4)
    provider = FakeProvider()
    tb.data_service = DataService(store, provider)
    tb.data_service.financials("600176")
    calls = []
    tb.search_service = SimpleNamespace(search=lambda q, count: calls.append(q) or [{"title": q}])
    tb.begin_task(2)
    for i in range(25):
        tb.search_sources(str(i))
    tb.fetch_financials()
    assert store.get_budget(tb.budget_id)["used_retrieval_calls"] == 0
    tb.web_search("玻纤  市场")
    tb.web_search(" 玻纤 市场 ")
    tb.web_search("电子布")
    with pytest.raises(BudgetExceeded):
        tb.web_search("库存")
    tb.begin_task(1)
    tb.web_search("库存")
    assert len(calls) == store.get_budget(tb.budget_id)["used_retrieval_calls"] == 3


def test_cache_refresh_removes_stale_members_without_losing_history(store):
    provider = FakeProvider()
    svc = DataService(store, provider)
    svc.financials("600176")
    provider.records = []
    svc.financials("600176", refresh=True)
    assert svc.financials("600176") == []
    assert provider.calls == 2
    assert store.query_one("SELECT record_id FROM records")["record_id"] == "AK-TEST0001"


def test_pdf_failure_keeps_title_and_reports_reason(store, monkeypatch):
    from app.adapters import cninfo

    row = announcement_row(1200099, "法律意见书", "2026-12-10")
    provider = FakeProvider()
    provider.announcements = lambda *args: [row]
    monkeypatch.setattr(cninfo, "download", lambda url: b"%PDF-invalid")
    records, errors = DataService(store, provider).coverage_announcements("600176", NOW)
    assert records[0].label == row.label and not records[0].pdf_text
    assert errors[0]["material_id"] == row.record_id
    assert store.query_one("SELECT status FROM fetch_log WHERE kind='announcement_pdf'")["status"] == "error"


def test_legacy_evidence_resolves_each_link_without_mutating_source(env):
    store = env.store
    records = [announcement_row(1300001, "公告一", "2026-12-08"),
               announcement_row(1300002, "公告二", "2026-12-09")]
    store.save_records("announcement", "fake", "600176", "{}", records, "1")
    tb = make_toolbox(store)
    sources, evidence, _ = data_records_to_domain(records, tb.brief)
    legacy = sources[0].model_dump(mode="json")
    legacy["source_id"] = "SRC-AK-ANN-600176"
    store.upsert_source("CASE-T1", legacy)
    for ev, record in zip(evidence, records):
        ev.source_id = legacy["source_id"]
        store.upsert_evidence("CASE-T1", "RUN-T1", ev.model_dump(mode="json"))
        data = env.client.get(f"/api/evidence/{ev.evidence_id}?case_id=CASE-T1").json()
        assert data["source"]["url"] == record.url
    assert store.list_sources("CASE-T1") == [legacy]
