"""数字复核正反例，不依赖外部服务或本地业务库。"""
from datetime import datetime

import pytest

from app.domain.admission import quote_supports_claim, verify_claims
from app.domain.schemas import ClaimDraft, Evidence, Locator, Source


@pytest.mark.parametrize(("claim", "quote", "expected"), [
    ("营业收入1.23亿元", "营业收入12,345.00万元", True),
    ("营业收入1.24亿元", "营业收入12,345.00万元", False),
    ("营业收入1.24亿元", "营业收入12,350.00万元", True),
    ("营业收入1.23亿元", "营业收入1.23万元", False),
    ("营业收入1.23亿元", "营业收入1.23亿美元", False),
    ("营业收入1.23亿元", "营业收入4.56亿元，营业成本1.23亿元", False),
    ("投资活动现金流量净额-1.23亿元", "单位：元\n投资活动现金流量净额 -123,000,000.00", True),
    ("投资活动现金流量净额1.23亿元", "投资活动现金流量净额 -1.23亿元", False),
    ("客户按100%计提", "计提比例（%）\n客户 100.00", True),
    ("客户按100%计提", "金额100元", False),
    ("期初余额9.12亿元", "单位：元\n短期借款 177,000,000 912,000,000 223,000,000", False),
    ("长期借款余额1.00亿元", "长期借款1.00亿元，含一年内到期部分", False),
    ("董事会审议了项目", "公告：关于投资项目的公告", False),
    ("2026年7月公告项目", "2026-07-05 公告：关于投资项目的公告", True),
    ("7月5日实施回购", "2026-07-05 公告：首次回购公告", False),
    ("7月4日实施回购", "7月4日以集中竞价方式实施回购。", True),
    ("归母净利润3.27亿元", "归母净利润4亿元，扣非归母净利润3.27亿元", False),
    ("扣除非经常性损益后归母净利润3.27亿元", "扣非归母净利润3.27亿元", True),
])
def test_amounts_scopes_and_dates(claim, quote, expected):
    assert quote_supports_claim(claim, quote)[0] is expected


def test_document_context_only_adds_report_period_and_unit():
    header = "单位：元\n管理费用 555,000,000.00\n"
    quote = "管理费用 321,000,000.00"
    src = Source(source_id="SRC-1", origin_id="SRC-1", publisher="公司",
                 title="2026-04-10 某企业2025年年度报告", text_body=header + quote,
                 disclosed_at=datetime.fromisoformat("2026-04-10T00:00:00+08:00"))
    ev = Evidence(evidence_id="EVD-1", source_id=src.source_id, company="公司", quote=quote,
                  admission_status="admitted", locator=Locator(locator_type="pdf_page",
                  page=2, span=[len(header),len(header+quote)],quote=quote))
    drafts = [ClaimDraft(text=t, claim_type="disclosed_fact", support_evidence_ids=["EVD-1"]) for t in (
        "2025年管理费用3.21亿元", "2026年管理费用3.21亿元", "2025年管理费用5.55亿元")]
    results = verify_claims(drafts,[ev],sources={src.source_id:src})
    assert [r["verified"] for r in results] == [True,False,False]


def test_forecasts_require_actual_extrema_for_each_year():
    reports = ("2026-09-01 研报：甲 2027E 收益 1.21元/股、2027E 市盈率 13.2倍\n"
               "2026-09-02 研报：乙 2027E 收益 1.51元/股、2027E 市盈率 10.1倍")
    claim = "2027年每股收益预测区间1.21元至1.51元，市盈率区间10.1倍至13.2倍"
    assert quote_supports_claim(claim,reports)[0]
    assert not quote_supports_claim(claim,reports + "\n研报：丙 2027E 收益 1.08元/股")[0]
    assert not quote_supports_claim(claim,reports.replace("2027E", "2028E"))[0]


def test_single_quarter_and_cumulative_cannot_swap_columns():
    quote = ("单位：元 币种：人民币\n项目 本报告期 同比（%） 年初至报告期末 同比（%）\n"
             "营业收入 300,000,000.00 7.00 700,000,000.00 3.00")
    assert quote_supports_claim("单季营业收入3亿元，前三季度营业收入7亿元", quote)[0]
    assert not quote_supports_claim("单季营业收入7亿元，前三季度营业收入3亿元", quote)[0]
    assert not quote_supports_claim("单季营业收入3亿元", quote.replace("人民币","美元"))[0]


def test_eps_has_own_unit_period_and_share_basis():
    quote = ("本报告期 同比（%） 年初至报告期末 同比（%）\n"
             "基本每股收益（元／股） 0.61 12.22 1.31 10.23\n"
             "稀释每股收益（元/股） 0.60 11.22 1.30 9.23")
    assert quote_supports_claim("单季基本每股收益0.61元，累计基本每股收益1.31元", quote)[0]
    for text in ("单季基本每股收益1.31元", "单季基本每股收益0.60元", "基本每股收益12.22元", "营业收入0.61元"):
        assert not quote_supports_claim(text, quote)[0]


def test_balance_opening_is_second_column_only_with_date_header():
    quote = "单位：元\n项目 2026 年 9 月 30 日 2025 年 12 月 31 日\n在建工程 300,000,000.00 500,000,000.00"
    assert quote_supports_claim("在建工程期初5亿元",quote)[0]
    assert not quote_supports_claim("在建工程期初3亿元",quote)[0]
    assert not quote_supports_claim("在建工程期初5亿元",quote.replace("2025 年 12 月 31 日","本期减少"))[0]
    assert not quote_supports_claim("在建工程期初5亿元，显示大量转固",quote)[0]


def test_range_separator_is_not_negative_sign():
    assert quote_supports_claim("拟回购10.2万股至15.2万股","拟回购10.2 万股(含)-15.2 万股(含)")[0]
