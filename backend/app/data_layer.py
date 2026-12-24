"""统一数据层：DataRecord 标准记录 + SQLite 缓存 + 抓取日志。

所有外部数据（财务三表、公告，后续宏观/风险指标）都先标准化为 DataRecord 再入库：
- datasets：数据集与 provider、schema 版本；
- records：标准化记录（含原始值、单位、披露/可知时间、定位、raw_hash）；
- fetch_log：每次抓取的状态、耗时、错误与记录数，失败同样留痕。

缓存按 (kind, symbol, params_key) 维度，默认 TTL 12 小时（DATA_CACHE_TTL_HOURS）。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from pydantic import BaseModel, Field

from .store import Store, now_iso

CN_TZ = timezone(timedelta(hours=8))
DATA_SCHEMA_VERSION = "1.0"


class DataUnavailable(Exception):
    """数据源不可用或返回为空；上层必须登记缺口，不得编造数值。"""


class DataRecord(BaseModel):
    """标准化数据记录：value 一律 Decimal 字符串，时间为 ISO 字符串。"""

    record_id: str
    provider: str
    dataset: str
    symbol: str
    period: str | None = None
    metric: str | None = None
    label: str = ""
    value: str | None = None
    unit: str = ""
    variable_key: str | None = None
    text: str = ""
    disclosed_at: datetime | None = None
    available_at: datetime
    time_assumption: str | None = None
    url: str | None = None
    locator: dict[str, Any] = Field(default_factory=dict)
    revision: int = 1
    raw_hash: str = ""
    fetched_at: datetime
    pdf_text: str | None = None
    pdf_hash: str | None = None


class DataService:
    """provider 与业务之间的唯一入口：TTL 缓存、落库、抓取日志。"""

    def __init__(self, store: Store, provider: Any = None, ttl_hours: int = 12) -> None:
        self.store = store
        self.ttl = timedelta(hours=ttl_hours)
        if provider is None:
            from .adapters.fundamentals import AkshareFundamentals  # 延迟导入，避免循环依赖

            provider = AkshareFundamentals()
        self.provider = provider

    # ------------------------------------------------------------- public
    def financials(self, symbol: str, periods: int = 4, refresh: bool = False, *, on_miss=None) -> list[DataRecord]:
        params = {"periods": periods}
        return self._cached(
            "financials", symbol, params, lambda: self.provider.financials(symbol, periods=periods), refresh, on_miss
        )

    def announcements(self, symbol: str, days: int = 90, refresh: bool = False, *, as_of: datetime | None = None, on_miss=None) -> list[DataRecord]:
        end = (as_of or datetime.now(CN_TZ)).astimezone(CN_TZ).date()
        start = end - timedelta(days=days)
        params = {"start": start.isoformat(), "end": end.isoformat()}
        return self._cached(
            "announcement", symbol, params, lambda: self.provider.announcements(symbol, start, end), refresh, on_miss
        )

    def coverage_announcements(self, symbol, as_of, workers=3, limit=40):
        """最近九十天公告，另取四类最新定期报告。下载额度独立于模型检索。"""
        from .adapters.cninfo import select_announcements, fetch_documents

        rows = select_announcements(self.announcements(symbol, days=460, as_of=as_of), as_of)
        failures = []
        index = {r.record_id: r for r in rows}
        for key, document, error in fetch_documents(rows[:limit], self.store, workers):
            r = index[key]
            if document is None:
                failures.append({"material_id": key, "error": f"{r.label}：{error}"})
                continue
            url, digest, text, _ = document
            index[key] = r.model_copy(update={"url": url, "pdf_hash": digest, "pdf_text": text,
                "text": f"{r.period} 公告：{r.label}（来源：巨潮资讯）。"})
        if len(rows) > limit:
            failures.append({"material_id": "pdf_limit", "error": f"另有 {len(rows)-limit} 份公告仅采集题录"})
        return list(index.values()), failures

    def research_reports(self, symbol: str, days: int = 365, refresh: bool = False, *, on_miss=None) -> list[DataRecord]:
        params = {"days": days}
        return self._cached(
            "research_report", symbol, params, lambda: self.provider.research_reports(symbol, days=days), refresh, on_miss
        )

    # ------------------------------------------------------------ internal
    def _cached(
        self,
        kind: str,
        symbol: str,
        params: dict[str, Any],
        fetch: Callable[[], list[DataRecord]],
        refresh: bool,
        on_miss: Callable[[], None] | None = None,
    ) -> list[DataRecord]:
        params_key = json.dumps(params, sort_keys=True, ensure_ascii=False)
        if not refresh:
            last = self.store.last_fetch(kind, symbol, params_key)
            if last:
                try:
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(last).astimezone(timezone.utc)
                except ValueError:
                    age = self.ttl + timedelta(seconds=1)
                if age <= self.ttl:
                    return self.store.list_records(kind, symbol, params_key)
        if on_miss:
            on_miss()
        started = time.monotonic()
        try:
            records = fetch()
        except DataUnavailable as exc:
            self.store.log_fetch(kind, symbol, params_key, "error", error=str(exc), duration_ms=int((time.monotonic() - started) * 1000))
            raise
        except Exception as exc:  # 网络/解析异常统一口径
            err = f"{type(exc).__name__}: {exc}"
            self.store.log_fetch(kind, symbol, params_key, "error", error=err, duration_ms=int((time.monotonic() - started) * 1000))
            raise DataUnavailable(err) from exc
        self.store.save_records(kind, self.provider.source, symbol, params_key, records, DATA_SCHEMA_VERSION)
        self.store.log_fetch(
            kind, symbol, params_key, "ok", record_count=len(records), duration_ms=int((time.monotonic() - started) * 1000)
        )
        return records


def records_summary(records: list[DataRecord], limit: int = 60) -> list[dict[str, Any]]:
    """给研究员的紧凑摘要：保留证据 ID、报告期、标签、值与可知时间。"""
    out: list[dict[str, Any]] = []
    for r in records[:limit]:
        out.append(
            {
                "record_id": r.record_id,
                "dataset": r.dataset,
                "period": r.period,
                "label": r.label,
                "value": r.value,
                "unit": r.unit,
                "variable_key": r.variable_key,
                "available_at": r.available_at.isoformat(),
                "url": r.url,
                "text": r.text,
            }
        )
    return out


__all__ = ["DataRecord", "DataService", "DataUnavailable", "records_summary", "DATA_SCHEMA_VERSION", "now_iso"]
