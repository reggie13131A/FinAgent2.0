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
