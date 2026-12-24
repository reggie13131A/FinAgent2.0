"""第四阶段 V0.4：基金披露筛选、穿透汇总与规格第 8 节对照测试。"""
from __future__ import annotations

from datetime import date
from fractions import Fraction as F
from math import exp, fsum, isclose, log

import pytest

from conftest import make_env
from app.disclosures import build_plans, load_disclosures, look_through
from app.risk import PortfolioError


# ---------------------------------------------------------------------------
# 规格第 8 节：标准库对照测试（CE / ES95 / 敞口）
# ---------------------------------------------------------------------------

def test_spec_section_8_reference_numbers():
    def ce(values, gamma):
        if not values or min(values) <= 0:
            return None
        logs = [log(v) for v in values]
        if gamma == 1:
            return exp(fsum(logs) / len(values))
        y = [(1 - gamma) * t for t in logs]
        m = max(y)
        return exp((m + log(fsum(exp(t - m) for t in y) / len(y))) / (1 - gamma))

    def es95(losses):
        a = sorted(losses, reverse=True)
        n = len(a)
        assert n >= 500
        q, r = divmod(n, 20)
        return F(20 * sum(a[:q]) + r * a[q], n)

    def exposure(s):
        weights = [F(2, 10), F(3, 10), F(4, 10)]
        b, d, e = [60000 * w for w in weights]
        unknown = 60000 * (1 - sum(weights))
        cash = 40000 - s
        assert b + s + d + e + unknown + cash == 100000
        return b + s, b + s + d, unknown

    rows = (
        [(18000, -2000)] * 10
        + [(6000, 6000)] * 15
        + [(3000, 1000)] * 75
        + [(-3000, -2000)] * 300
        + [(0, 0)] * 100
    )
    results = {}
    for s in (0, 10000, 20000):
        losses = [a + F(b * s, 20000) for a, b in rows]
        wealth = [100000 - v for v in losses]
        c = [ce(wealth, g) for g in (1, 3, 6)]
        assert min(wealth) <= c[2] <= c[1] <= c[0] <= sum(wealth) / 500
        assert exposure(s) == (12000 + s, 30000 + s, 6000)
        results[s] = es95(losses), c[1]

    assert [v[0] for v in results.values()] == [10800, 12200, 13600]
    assert [round(v[1], 2) for v in results.values()] == [100571.08, 100960.09, 101322.66]
    assert round(results[10000][1] - results[0][1], 2) == 389.02
    eligible = [s for s in results if results[s][0] <= 13000]
    assert max(eligible, key=lambda s: results[s][1]) == 10000
    assert not any(v[0] <= 10000 for v in results.values())
    assert ce([0, 100000], 3) is None
    assert isclose(ce([100000] * 500, 6), 100000)
    risky = [80000, 130000] * 250
    assert ce(risky, 1) > 100000 > ce(risky, 6)


# ---------------------------------------------------------------------------
# E01：同一期两份披露，研究日后修订
# ---------------------------------------------------------------------------

class CalendarProvider:
    source = "test"
    adjustment = "forward_adjusted"

    def trading_dates(self, start, end):
        days = [
            date(2026, 10, 26),
            date(2026, 10, 27),
            date(2026, 12, 18),
            date(2026, 12, 21),
            date(2026, 12, 22),
        ]
        return [d for d in days if start <= d <= end]


def _demo_as_of(as_of):
    return load_disclosures(["DEMO02"], as_of, provider=CalendarProvider())


def test_e01_revision_after_research_date_not_used():
    early = _demo_as_of("2026-12-18T15:00:00+08:00")
    fund = early["funds"]["DEMO02"]
    assert fund["status"] == "ok"
    assert fund["report_end"] == "2026-09-30"
    assert fund["published_at"] == "2026-10-25"
    assert fund["availability_assumption"] == "next_trading_day_open"
    weights = {i["symbol"]: i["weight"] for i in fund["items"]}
    assert weights == {"DEMO01": "0.20", "002475": "0.30", "600031": "0.40"}
    assert fund["identified_weight"] == "0.90"

    later = _demo_as_of("2026-12-21T23:59:00+08:00")
    fund2 = later["funds"]["DEMO02"]
    assert fund2["published_at"] == "2026-12-20"
    assert "修订" in fund2["source"]
    weights2 = {i["symbol"]: i["weight"] for i in fund2["items"]}
    assert weights2["DEMO01"] == "0.18"


def test_e01_date_only_publication_waits_next_trading_day_open():
    # 公开日 2026-10-25 只有日期：按下一个交易日开盘后可用
    before_open = _demo_as_of("2026-10-25")
    fund = before_open["funds"]["DEMO02"]
    assert fund["report_end"] == "2026-06-30"  # 09-30 报告尚未可用
    assert {i["symbol"]: i["weight"] for i in fund["items"]}["DEMO01"] == "0.10"

    after_open = _demo_as_of("2026-10-26T09:30:00+08:00")
    fund2 = after_open["funds"]["DEMO02"]
    assert fund2["report_end"] == "2026-09-30"
    assert fund2["available_at"] == "2026-10-26T09:30:00+08:00"

    still_old = _demo_as_of("2026-12-20")
    assert still_old["funds"]["DEMO02"]["published_at"] == "2026-10-25"


def test_missing_published_at_and_invalid_records_are_unknown():
    store = {
        "source": "test",
        "records": [
            {
                "id": "no-pub",
                "fund": "510300",
                "report_end": "2026-09-30",
                "published_at": None,
                "weight_basis": "净资产",
                "items": [{"symbol": "600176", "weight": "0.50"}],
            },
            {
                "id": "bad-basis",
                "fund": "159915",
                "report_end": "2026-09-30",
                "published_at": "2026-10-01",
                "weight_basis": "成本",
                "items": [{"symbol": "600176", "weight": "0.50"}],
            },
            {
                "id": "too-much",
                "fund": "512100",
                "report_end": "2026-09-30",
                "published_at": "2026-10-01",
                "weight_basis": "净资产",
                "items": [
                    {"symbol": "600176", "weight": "0.60"},
                    {"symbol": "600031", "weight": "0.50"},
                ],
            },
            {
                "id": "negative",
                "fund": "512200",
                "report_end": "2026-09-30",
                "published_at": "2026-10-01",
                "weight_basis": "净资产",
                "items": [{"symbol": "600176", "weight": "-0.10"}],
            },
            {
                "id": "non-stock",
                "fund": "512300",
                "report_end": "2026-09-30",
                "published_at": "2026-10-01",
                "weight_basis": "净资产",
                "items": [
                    {"symbol": "600176", "weight": "0.20"},
                    {"symbol": "510300", "weight": "0.30"},
                    {"symbol": "CASH", "weight": "0.10"},
                ],
            },
        ],
    }
    res = load_disclosures(
        ["510300", "159915", "512100", "512200", "512300", "600176"],
        "2026-12-18T15:00:00+08:00",
        provider=CalendarProvider(),
        store=store,
    )
    assert set(res["funds"]) == {"510300", "159915", "512100", "512200", "512300"}
    for code in ("510300", "159915", "512100", "512200"):
        assert res["funds"][code]["status"] == "unknown"
        assert res["funds"][code]["reason"]
    ok = res["funds"]["512300"]
    assert ok["status"] == "ok"
    assert ok["identified_weight"] == "0.20"  # 只有 600176 可识别为股票
    assert [i["symbol"] for i in ok["items"]] == ["600176"]


# ---------------------------------------------------------------------------
# E02 / E03 / E04：穿透汇总
# ---------------------------------------------------------------------------

def test_e02_fund_unknown_when_disclosure_unavailable_keeps_amount():
    plans = build_plans({"DEMO02": 60000}, 40000, "DEMO01", 20000)
    assert [p["amount_cny"] for p in plans] == [0, 10000, 20000]
    plan_full = plans[-1]
    disc_ok = load_disclosures(["DEMO02"], "2026-12-18", provider=CalendarProvider())
    lt = look_through(plan_full, disc_ok)
    assert lt["by_stock"]["DEMO01"] == 32000
    assert lt["direct"]["DEMO01"] == 20000
    assert lt["indirect"]["DEMO01"] == 12000
    assert lt["by_industry"] == {"电子": 30000 + 20000, "机械": 24000}
    assert lt["unknown_cny"] == 6000
    assert abs(lt["fund_coverage"] - F(9, 10)) == 0
    assert abs(lt["stock_coverage"] - F(74, 100)) == 0

    disc_offline = {
        "funds": {
            "DEMO02": {
                "fund": "DEMO02",
                "status": "unknown",
                "reason": "披露服务不可用",
                "items": [],
            }
        }
    }
    lt2 = look_through(plan_full, disc_offline)
    assert lt2["by_stock"]["DEMO01"] == 20000
    assert lt2["unknown_cny"] == 60000
    assert lt2["fund_coverage"] == 0
    assert any("间接持仓未知" in w for w in lt2["warnings"])


def test_e03_missing_industry_is_separate_bucket():
    store = {
        "source": "test",
        "industry_map": {"002475": "电子", "600031": "机械"},
        "records": [
            {
                "id": "f1",
                "fund": "510300",
                "fund_name": "测试基金",
                "report_end": "2026-09-30",
                "published_at": "2026-10-01",
                "source": "测试披露",
                "weight_basis": "净资产",
                "items": [
                    {"symbol": "DEMO01", "weight": "0.20"},
                    {"symbol": "002475", "weight": "0.30"},
                    {"symbol": "600031", "weight": "0.40"},
                ],
            }
        ],
    }
    disc = load_disclosures(["510300"], "2026-12-18", provider=CalendarProvider(), store=store)
    plans = build_plans({"510300": 60000}, 40000, "DEMO01", 20000)
    lt = look_through(plans[-1], disc)
    assert lt["by_stock"]["DEMO01"] == 32000
    assert lt["industry_unknown"] == 32000
    assert lt["by_industry"] == {"电子": 18000, "机械": 24000}
    assert lt["unknown_cny"] == 6000
    assert lt["cash_cny"] == 20000


def test_e04_multiple_funds_show_each_contribution():
    store = {
        "source": "test",
        "industry_map": {"600176": "电子"},
        "records": [
            {
                "id": "f-510300",
                "fund": "510300",
                "fund_name": "基金一",
                "report_end": "2026-09-30",
                "published_at": "2026-10-01",
                "source": "来源一",
                "weight_basis": "净资产",
                "items": [{"symbol": "600176", "weight": "0.05"}],
            },
            {
                "id": "f-159915",
                "fund": "159915",
                "fund_name": "基金二",
                "report_end": "2026-09-30",
                "published_at": "2026-10-02",
                "source": "来源二",
                "weight_basis": "净资产",
                "items": [{"symbol": "600176", "weight": "0.10"}],
            },
        ],
    }
    disc = load_disclosures(["510300", "159915"], "2026-12-18", provider=CalendarProvider(), store=store)
    plans = build_plans({"510300": 60000, "159915": 50000, "600176": 2000}, 10000, "600176", 0)
    assert len(plans) == 1
    lt = look_through(plans[0], disc)
    assert lt["direct"]["600176"] == 2000
    assert lt["indirect"]["600176"] == 8000
    assert lt["by_stock"]["600176"] == 10000
    contribs = []
    for detail in lt["details"]:
        for c in detail["contributions"]:
            if c["symbol"] == "600176":
                contribs.append((detail["fund"], c["amount"], c["source"]))
    assert contribs == [("510300", 3000, "来源一"), ("159915", 5000, "来源二")]


def test_build_plans_dedupes_and_validates():
    p1 = build_plans({"600176": 100}, 50, "600176", 0)
    assert len(p1) == 1 and p1[0]["positions"]["600176"] == 100
    p2 = build_plans({}, 50, "600176", 1)
    assert [p["amount_cny"] for p in p2] == [0, 1]
    p3 = build_plans({}, 50, "600176", 50)
    assert [p["amount_cny"] for p in p3] == [0, 25, 50]
    with pytest.raises(ValueError):
        build_plans({}, 50, "600176", 51)
    with pytest.raises(ValueError):
        build_plans({}, 0, "600176", 0)


# ---------------------------------------------------------------------------
# API：/api/portfolio/disclosures
# ---------------------------------------------------------------------------

def test_api_disclosures_contract(tmp_path):
    env = make_env(tmp_path)
    res = env.client.post(
        "/api/portfolio/disclosures",
        json={"etf_codes": ["DEMO02", "510300", "600176", "DEMO02"], "as_of": "2026-12-18T15:00:00+08:00"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["source"] == "fixture"
    assert body["industry_effective_date"] == "2026-12-01"
    assert body["funds"]["DEMO02"]["status"] == "ok"
    assert body["funds"]["DEMO02"]["identified_weight"] == "0.90"
    assert body["funds"]["510300"]["status"] == "unknown"
    assert "600176" not in body["funds"]
    assert body["industry_map"]["DEMO01"] == "电子"

    for payload in (
        {"etf_codes": "DEMO02", "as_of": "2026-12-18"},
        {"etf_codes": ["ABC"], "as_of": "2026-12-18"},
        {"etf_codes": ["DEMO02"], "as_of": "bad-date"},
        {"etf_codes": ["DEMO02"]},
    ):
        r = env.client.post("/api/portfolio/disclosures", json=payload)
        assert r.status_code == 422, (payload, r.text)
        assert r.json()["code"] == "INVALID_INPUT"
