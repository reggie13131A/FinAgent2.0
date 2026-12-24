"""收盘后批处理：拉取沪深300行情 → 重算因子 → 原子替换运行时快照。

只做调度与落盘，模型计算仍由交付包 market_engine 完成；失败时保留上一版快照。
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .adapters.csi300 import Csi300Data, IndexDataConflict, IndexDataUnavailable, write_engine_inputs
from .config import Settings
from .regime import CST, ensure_vendor_importable


class SnapshotUpdateError(Exception):
    """批处理失败：行情、日历或引擎计算不可用。"""

    def __init__(self, message: str, notes: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.notes = notes or []


def latest_allowed_day(now: datetime | None = None) -> date:
    """北京时间 18 点前只用前一日及更早（与交付包 cutoff 保持一致）。"""
    current = (now or datetime.now(CST)).astimezone(CST)
    return current.date() - timedelta(days=1 if current.hour < 18 else 0)


def resolve_target_day(days: list[date], requested: str | date | None, latest: date) -> date:
    """显式指定优先；未指定则取最近一个已收盘的交易日。"""
    if requested is None:
        candidates = [d for d in days if d <= latest]
        if not candidates:
            raise SnapshotUpdateError(f"交易日历中没有不晚于 {latest} 的交易日")
        return candidates[-1]
    target = requested if isinstance(requested, date) else date.fromisoformat(str(requested))
    if target > latest:
        raise SnapshotUpdateError(f"{target} 尚未收盘（18 点后可用），当前可更新到 {latest}")
    if target not in set(days):
        raise SnapshotUpdateError(f"{target} 不在交易日历中")
    return target


def update_market_snapshot(
    settings: Settings,
    day: str | date | None = None,
    data: Csi300Data | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """执行一次收盘后批处理；成功返回快照摘要，失败抛 SnapshotUpdateError。"""
    started = time.time()
    ensure_vendor_importable()
    try:
        from market_engine import update as engine_update
    except Exception as exc:
        raise SnapshotUpdateError(f"大盘量化引擎不可用：{type(exc).__name__}: {exc}") from exc

    latest = latest_allowed_day(now)
    source = data or Csi300Data(settings.market_cache_dir)
    notes: list[str] = []
    try:
        calendar_result = source.calendar(end=latest)
        price_result = source.prices(end=latest)
    except IndexDataConflict as exc:
        raise SnapshotUpdateError(f"行情源冲突，拒绝生成快照：{exc}", notes) from exc
    except IndexDataUnavailable as exc:
        raise SnapshotUpdateError(str(exc), notes) from exc

    notes.extend(calendar_result.notes)
    notes.extend(price_result.notes)
    days: list[date] = calendar_result.values
    target = resolve_target_day(days, day, latest)

    prices_csv, calendar_csv = write_engine_inputs(settings.market_cache_dir, price_result.values, days)
    output = Path(settings.market_snapshot_path)
    args = (str(prices_csv), str(calendar_csv), target.isoformat(), str(output))
    try:
        from .market_direction import direction_inputs
        inputs = direction_inputs(settings.market_cache_dir, target, refresh=data is None)
        result = engine_update(*args, **inputs)
    except Exception as direction_error:
        notes.append(f"十日方向不可用（{type(direction_error).__name__}），仅更新波动风险")
        try:
            result = engine_update(*args)
        except Exception as exc:
            raise SnapshotUpdateError(f"引擎计算失败，已保留上一版快照：{exc}", notes) from exc
    direction = result.get("direction_10d")

    return {
        "direction_10d": direction,
        "ok": True,
        "day": target.isoformat(),
        "status": result.get("status"),
        "as_of": result.get("as_of"),
        "trend": result.get("trend"),
        "trend_days": result.get("trend_days"),
        "risk_20d": result.get("risk_20d"),
        "risk_days": result.get("risk_days"),
        "high_volatility_5d": result.get("high_volatility_5d"),
        "snapshot_path": str(output),
        "prices_source": price_result.source,
        "calendar_source": calendar_result.source,
        "prices_days": len(price_result.values),
        "calendar_days": len(days),
        "notes": notes,
        "elapsed_seconds": round(time.time() - started, 1),
    }
