"""真实基本面数据源：akshare（东方财富财务三表 + 巨潮资讯个股公告）。

只负责取数与标准化为 DataRecord，不做投资判断：
- 时间口径：披露日期 NOTICE_DATE / 公告时间只有日期时，按当日日终（Asia/Shanghai）作为可知时点，
  并在 time_assumption 中显式说明，绝不伪造精确披露时刻；
- 单位：东财三表原始单位为元，value 保留 Decimal 字符串原文；引文同时给出“约合 X 亿元”便于阅读，
  换算仅为展示，不改变入库值；
- 可定位：locator 记录报表名、字段、报告期与来源 URL；
- 失败：任何接口异常统一抛 DataUnavailable，由上层登记缺口，不返回编造的数值。
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from ..data_layer import DataRecord, DataUnavailable
from ..domain.metrics import METRIC_MAP

CN_TZ = timezone(timedelta(hours=8))

# 报表中文名与东财接口参数
STATEMENTS = {
    "financial_income": ("stock_profit_sheet_by_report_em", "利润表"),
    "financial_balance": ("stock_balance_sheet_by_report_em", "资产负债表"),
    "financial_cash": ("stock_cash_flow_sheet_by_report_em", "现金流量表"),
}

EM_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/Index?type=web&code={code}"
CNINFO_URL = "http://www.cninfo.com.cn/new/disclosure/stock?stockCode={symbol}"


def _em_code(symbol: str) -> str:
    s = symbol.strip().upper()
    if len(s) == 8 and s[:2] in ("SH", "SZ", "BJ"):
        return s
    if s.isdigit() and len(s) == 6:
        if s[0] in ("6", "9", "5"):
            return f"SH{s}"
        if s[0] in ("0", "3", "1"):
            return f"SZ{s}"
        if s[0] in ("4", "8"):
            return f"BJ{s}"
    raise DataUnavailable(f"不支持的证券代码：{symbol}")


def _plain_code(symbol: str) -> str:
    s = symbol.strip().upper()
    return s[2:] if len(s) == 8 and s[:2] in ("SH", "SZ", "BJ") else s


def _day_end(value: Any) -> datetime | None:
    """只有披露日期时，按当日日终作为可知时点。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none", "nat"):
        return None
    try:
        d = date.fromisoformat(text[:10])
    except ValueError:
        return None
    return datetime.combine(d, time(23, 59, 59), tzinfo=CN_TZ)


def _period(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text or text.lower() in ("nan", "none", "nat"):
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def _decimal(value: Any) -> Decimal | None:
    text = str(value or "").strip()
    if not text or text.lower() in ("nan", "none", "nat"):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _quote(label: str, statement: str, period: str, value: Decimal, disclosed: datetime | None, report_type: str = "") -> str:
    """引文同时保留原始披露值与约合亿元展示值，便于论断引用与数字核验。"""
    yi = (value / Decimal("100000000")).quantize(Decimal("0.01"))
    tail = f"，披露日期 {disclosed.date().isoformat()}" if disclosed else "，披露日期未知"
    kind = f"{report_type}" if report_type else "报告期"
    return (
        f"{period} {statement}（{kind}）：{label}为 {format(value, 'f')} 元，约合 {format(yi, 'f')} 亿元"
        f"{tail}（数据源：东方财富，经 akshare 获取）。"
    )


def _rid(*parts: str) -> str:
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12].upper()
    return digest


class FundamentalsProvider(Protocol):
    source: str

    def financials(self, symbol: str, periods: int = 4) -> list[DataRecord]:  # pragma: no cover
        ...

    def announcements(self, symbol: str, start: date, end: date) -> list[DataRecord]:  # pragma: no cover
        ...


class AkshareFundamentals:
    """akshare 实现：东财三表（按报告期）+ 巨潮个股公告。"""

    source = "akshare"

    def __init__(self, ak_module: Any = None) -> None:
        self._ak = ak_module

    @property
    def ak(self) -> Any:
        if self._ak is None:
            import akshare as ak  # 延迟导入，避免无网络/未安装时影响其他模块

            self._ak = ak
        return self._ak

    def financials(self, symbol: str, periods: int = 4) -> list[DataRecord]:
        code = _em_code(symbol)
        plain = _plain_code(symbol)
        fetched_at = datetime.now(CN_TZ)
        records: list[DataRecord] = []
        errors: list[str] = []
        for dataset, (func_name, statement_cn) in STATEMENTS.items():
            try:
                df = getattr(self.ak, func_name)(symbol=code)
            except Exception as exc:
                errors.append(f"{statement_cn}：{type(exc).__name__}: {exc}")
                continue
            if df is None or getattr(df, "empty", True):
                errors.append(f"{statement_cn}：接口返回空表")
                continue
            # 同一报告期可能多次披露（修订），按披露日期保留最新一条
            rows = list(df.to_dict("records"))
            rows.sort(key=lambda r: str(r.get("NOTICE_DATE") or ""), reverse=True)
            seen_periods: set[str] = set()
            for row in rows:
                period = _period(row.get("REPORT_DATE"))
                if not period or period in seen_periods:
                    continue
                seen_periods.add(period)
                if len(seen_periods) > periods:
                    break
                disclosed = _day_end(row.get("NOTICE_DATE"))
                available = disclosed or fetched_at
                assumption = None if disclosed else "数据源未提供披露日期；可用时间仅记录抓取时间，不通过当时可知准入，需以公告披露日复核"
                if disclosed:
                    assumption = "披露日期仅有日期，按当日日终（Asia/Shanghai）作为可知时点"
                report_type = str(row.get("REPORT_TYPE") or "")
                for field, label, var_key in METRIC_MAP[dataset]:
                    if field not in row:
                        continue
                    value = _decimal(row.get(field))
                    if value is None:
                        continue
                    quote = _quote(label, statement_cn, period, value, disclosed, report_type)
                    raw_hash = _rid(dataset, plain, period, field, format(value, "f"), str(row.get("NOTICE_DATE") or ""))
                    records.append(
                        DataRecord(
                            record_id=f"AK-{raw_hash}",
                            provider=self.source,
                            dataset=dataset,
                            symbol=plain,
                            period=period,
                            metric=field,
                            label=label,
                            value=format(value, "f"),
                            unit="元",
                            variable_key=var_key,
                            text=quote,
                            disclosed_at=disclosed,
                            available_at=available,
                            time_assumption=assumption,
                            url=EM_URL.format(code=code),
                            locator={"table": statement_cn, "field": field, "period": period, "source": "eastmoney"},
                            raw_hash=raw_hash,
                            fetched_at=fetched_at,
                        )
                    )
        if not records:
            raise DataUnavailable("；".join(errors) or f"{symbol} 未取到财务三表数据")
        return records

    def announcements(self, symbol: str, start: date, end: date) -> list[DataRecord]:
        plain = _plain_code(symbol)
        fetched_at = datetime.now(CN_TZ)
        try:
            df = self.ak.stock_zh_a_disclosure_report_cninfo(
                symbol=plain, market="沪深京", start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d")
            )
        except Exception as exc:
            raise DataUnavailable(f"公告获取失败：{type(exc).__name__}: {exc}") from exc
        records: list[DataRecord] = []
        if df is None or getattr(df, "empty", True):
            return records
        for row in df.to_dict("records"):
            title = str(row.get("公告标题") or "").strip()
            if not title:
                continue
            disclosed = _day_end(row.get("公告时间"))
            available = disclosed or fetched_at
            url = str(row.get("公告链接") or "").strip() or CNINFO_URL.format(symbol=plain)
            period = str(row.get("公告时间") or "")[:10] or None
            raw_hash = _rid("announcement", plain, title, str(row.get("公告时间") or ""))
            records.append(
                DataRecord(
                    record_id=f"AK-{raw_hash}",
                    provider=self.source,
                    dataset="announcement",
                    symbol=plain,
                    period=period,
                    metric="announcement",
                    label=title,
                    value=None,
                    unit="",
                    variable_key=None,
                    text=f"{period or ''} 公告：{title}（来源：巨潮资讯，仅公告题录，未含正文；公告链接可定位原文）。",
                    disclosed_at=disclosed,
                    available_at=available,
                    time_assumption=(
                        "公告仅有日期，按当日日终（Asia/Shanghai）作为可知时点"
                        if disclosed
                        else "公告缺少披露日期；可用时间仅记录抓取时间，不通过当时可知准入"
                    ),
                    url=url,
                    locator={"table": "公告列表", "field": "公告标题", "period": period, "source": "cninfo"},
                    raw_hash=raw_hash,
                    fetched_at=fetched_at,
                )
            )
        return records

    def research_reports(self, symbol: str, days: int = 365) -> list[DataRecord]:
        """东方财富个股研报题录：报告名、机构、评级、盈利预测与 PDF 链接（不含正文）。"""
        plain = _plain_code(symbol)
        fetched_at = datetime.now(CN_TZ)
        try:
            df = self.ak.stock_research_report_em(symbol=plain)
        except Exception as exc:
            raise DataUnavailable(f"研报获取失败：{type(exc).__name__}: {exc}") from exc
        if df is None or getattr(df, "empty", True):
            return []
        start = fetched_at.date() - timedelta(days=days)
        records: list[DataRecord] = []
        for row in df.to_dict("records"):
            title = str(row.get("报告名称") or "").strip()
            if not title:
                continue
            period = _period(row.get("日期"))
            if period is None:
                continue
            day = date.fromisoformat(period)
            if day < start or day > fetched_at.date():
                continue
            org = str(row.get("机构") or "").strip() or "机构未标注"
            rating = str(row.get("东财评级") or "").strip()
            forecasts = []
            for key, value in row.items():
                text = str(key)
                if "盈利预测" not in text:
                    continue
                number = _decimal(value)
                if number is None:
                    continue
                year, _, metric = text.partition("-盈利预测-")
                unit = "元/股" if metric == "收益" else "倍"
                forecasts.append(f"{year}E {metric} {format(number, 'f')}{unit}")
            url = str(row.get("报告PDF链接") or "").strip() or EM_URL.format(code=_em_code(plain))
            disclosed = _day_end(period)
            raw_hash = _rid("research", plain, org, title, period)
            summary = (
                f"{period} 研报：{org}《{title}》"
                + (f"，评级 {rating}" if rating else "")
                + (f"；盈利预测 " + "、".join(forecasts[:6]) if forecasts else "")
                + "（来源：东方财富研报库，仅题录与预测字段，正文见 PDF 链接）。"
            )
            records.append(
                DataRecord(
                    record_id=f"AK-{raw_hash}",
                    provider=self.source,
                    dataset="research_report",
                    symbol=plain,
                    period=period,
                    metric="research_report",
                    label=title,
                    value=None,
                    unit="",
                    variable_key=None,
                    text=summary,
                    disclosed_at=disclosed,
                    available_at=disclosed or fetched_at,
                    time_assumption=(
                        "研报仅有发布日期，按当日日终（Asia/Shanghai）作为可知时点"
                        if disclosed
                        else "研报缺少发布日期；可用时间仅记录抓取时间，不通过当时可知准入"
                    ),
                    url=url,
                    locator={"table": "研报列表", "field": "报告名称", "period": period, "source": "eastmoney"},
                    raw_hash=raw_hash,
                    fetched_at=fetched_at,
                )
            )
        records.sort(key=lambda r: (r.period or "", r.record_id), reverse=True)
        return records
