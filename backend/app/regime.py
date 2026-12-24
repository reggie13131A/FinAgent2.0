"""大盘量化适配层：沪深300 历史回放（交付包 v3.0.0，vendor 在 backend/vendor/market_regime）。

交付包算法、因子口径与快照数据不做改动；本模块只负责三件事：
1. 每个进程只加载一次快照，避免每次请求重读 CSV；快照文件变化时自动重载；
2. 把交付包的时间口径与状态语义统一成调用方契约（请求日 / 实际可用日 / 是否回退）；
3. 把“仅诊断、不得当作方向或个股结论”的限制随结果返回，防止上层误用。

快照有两层：运行时快照（每日批处理产物）优先，缺失时回落到随交付包 vendor 的冻结基线。
研究引擎与前端展示的接入另行确认，这里只提供只读查询能力。
"""
from __future__ import annotations

import sys
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT

VENDOR_DIRS = (
    PROJECT_ROOT / "backend" / "vendor" / "market_regime",
    PROJECT_ROOT / "backend" / "vendor" / "market_engine",
)
DEFAULT_BASELINE = PROJECT_ROOT / "backend" / "vendor" / "market_regime" / "snapshot" / "market_v3.csv"
CST = timezone(timedelta(hours=8))

DISPLAY_NOTICE = (
    "趋势状态和高波动概率仅作风险诊断，"
    "不得展示为跌幅、下跌概率或个股结论。独立的十日方向结果仅供研究参考。"
)


class RegimeError(Exception):
    """大盘量化查询失败基类，映射为统一的错误响应。"""

    status_code = 500
    code = "REGIME_ERROR"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class RegimeUnavailable(RegimeError):
    """快照缺失、损坏或模块不可用（503）。"""

    status_code = 503
    code = "DATA_UNAVAILABLE"


class RegimeInvalidInput(RegimeError):
    """as_of 缺失或非法（422）。"""

    status_code = 422
    code = "INVALID_INPUT"


def ensure_vendor_importable() -> None:
    for vendor in VENDOR_DIRS:
        text = str(vendor)
        if vendor.exists() and text not in sys.path:
            sys.path.insert(0, text)


class MarketRegimeService:
    """交付包 MarketReplay 的进程内只读封装，支持运行时快照热切换。"""

    def __init__(self, snapshot_path: Path | str | None = None, baseline_path: Path | str | None = None) -> None:
        self._runtime = Path(snapshot_path) if snapshot_path else None
        self._baseline = Path(baseline_path) if baseline_path else DEFAULT_BASELINE
        self._lock = threading.Lock()
        self._replay: Any = None
        self._active: Path | None = None
        self._stamp: tuple[int, int] | None = None
        self._source = ""

    # -- 快照定位 -----------------------------------------------------------
    def _pick(self) -> tuple[Path | None, str]:
        if self._runtime and self._runtime.exists():
            return self._runtime, "runtime"
        if self._baseline and Path(self._baseline).exists():
            return Path(self._baseline), "baseline"
        return self._runtime or self._baseline, "missing"

    @property
    def snapshot_path(self) -> Path:
        return self._pick()[0] or DEFAULT_BASELINE

    @property
    def snapshot_source(self) -> str:
        self._maybe_reload()
        return self._source

    @staticmethod
    def _stamp_of(path: Path | None) -> tuple[int, int] | None:
        if path is None:
            return None
        try:
            stat = path.stat()
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size)

    # -- 加载 ---------------------------------------------------------------
    def _build(self, path: Path | None) -> Any:
        if path is None or not path.exists():
            raise RegimeUnavailable(f"大盘行情快照不存在：{path}")
        ensure_vendor_importable()
        try:
            from market_regime import MarketReplay
        except Exception as exc:  # 交付包缺失或依赖异常
            raise RegimeUnavailable(f"大盘量化模块不可用：{type(exc).__name__}: {exc}") from exc
        try:
            return MarketReplay(str(path))
        except Exception as exc:  # 快照损坏、列缺失、日期乱序等
            raise RegimeUnavailable(f"大盘行情快照不可用：{exc}") from exc

    def _maybe_reload(self) -> Any:
        path, source = self._pick()
        stamp = self._stamp_of(path)
        if self._replay is not None and path == self._active and stamp == self._stamp:
            return self._replay
        with self._lock:
            if self._replay is not None and path == self._active and stamp == self._stamp:
                return self._replay
            self._replay = self._build(path)
            self._active = path
            self._stamp = stamp
            self._source = source
            return self._replay

    def reload(self) -> dict[str, Any]:
        """批处理替换快照后主动调用；返回新快照元信息。"""
        with self._lock:
            self._replay = None
            self._active = None
            self._stamp = None
            self._source = ""
        return self.meta()

    # -- 元信息 -------------------------------------------------------------
    def meta(self) -> dict[str, Any]:
        replay = self._maybe_reload()
        snapshot = getattr(replay, "_snapshot", None)
        days: list[date] = list(getattr(snapshot, "dates", []) or [])
        return {
            "index": "000300",
            "index_name": "沪深300",
            "mode": "historical_replay",
            "validation_status": "diagnostic_only",
            "available_from": days[0].isoformat() if days else None,
            "available_to": days[-1].isoformat() if days else None,
            "trading_days": len(days),
            "delivery_version": "3.0.0",
            "snapshot_source": self._source,
        }

    # -- 查询 ---------------------------------------------------------------
    def get(self, as_of: Any = None) -> dict[str, Any]:
        """按截止时刻取大盘量化快照；返回统一契约，不修改交付包语义。"""
        if as_of is None or (isinstance(as_of, str) and not as_of.strip()):
            raise RegimeInvalidInput("缺少 as_of：请提供查询日期或时间（如 2026-12-22 或 2026-12-22T18:00:00+08:00）")
        replay = self._maybe_reload()
        ensure_vendor_importable()
        from market_regime.infra import cutoff

        try:
            requested_day = cutoff(as_of)
            raw = replay.get(as_of)
        except (ValueError, TypeError) as exc:
            raise RegimeInvalidInput(f"as_of 不是合法日期：{exc}") from exc

        status = raw.get("status")
        actual_as_of = raw.get("as_of")
        actual_day = actual_as_of[:10] if isinstance(actual_as_of, str) else None
        requested = requested_day.isoformat()
        direction = raw.get("direction_10d") if status == "ok" else None
        if direction:
            direction = dict(direction, as_of=actual_as_of, model_version="v3-M1-M4-M5-M6",
                             target="close[t+11] > close[t+1]", source=self._source)
        return {
            "contract_version": "market.v1",
            "direction_10d": direction,
            "status": status,
            "index": raw.get("index", "000300"),
            "index_name": "沪深300",
            "mode": raw.get("mode", "historical_replay"),
            "validation_status": raw.get("validation_status", "diagnostic_only"),
            "requested_as_of": requested,
            "actual_as_of": actual_as_of,
            "fallback_used": bool(actual_day and actual_day != requested),
            "current_interpretation_allowed": status == "ok",
            "trend": raw.get("trend"),
            "trend_days": raw.get("trend_days"),
            "return20": raw.get("return20"),
            "risk_20d": raw.get("risk_20d"),
            "risk_days": raw.get("risk_days"),
            "volatility_20d_ann": raw.get("volatility_20d_ann"),
            "volatility_boundaries": raw.get("volatility_boundaries"),
            "hmm": raw.get("hmm"),
            "high_volatility_5d": raw.get("high_volatility_5d"),
            "display_notice": DISPLAY_NOTICE,
            "snapshot": self.meta(),
        }

    # -- 历史分位 -----------------------------------------------------------
    def history(self, as_of: Any = None, window: int = 250) -> dict[str, Any]:
        """返回查询日之前 window 个交易日的走势与当前值的历史分位。

        分位口径：窗口内不高于当前值的交易日占比，用于回答“当前处于历史的什么位置”，
        不是预测、也不是涨跌概率。
        """
        if as_of is None or (isinstance(as_of, str) and not as_of.strip()):
            raise RegimeInvalidInput("缺少 as_of：请提供查询日期或时间（如 2026-12-23）")
        try:
            window = int(window)
        except (TypeError, ValueError) as exc:
            raise RegimeInvalidInput(f"window 不是整数：{window}") from exc
        if window < 20 or window > 2000:
            raise RegimeInvalidInput("window 需在 20 到 2000 之间")

        replay = self._maybe_reload()
        ensure_vendor_importable()
        from market_regime.infra import Snapshot, cutoff

        snapshot: Snapshot = replay._snapshot
        try:
            day = cutoff(as_of)
        except (ValueError, TypeError) as exc:
            raise RegimeInvalidInput(f"as_of 不是合法日期：{exc}") from exc

        index = 0
        for position, value in enumerate(snapshot.dates):
            if value <= day:
                index = position + 1
        rows = snapshot.rows[:index]
        if not rows:
            raise RegimeUnavailable(f"截止 {day} 没有可用的历史快照")

        sliced = rows[-window:]
        points = [
            {
                "date": row["date"],
                "trend": row["trend"],
                "risk": row["risk"],
                "volatility_20d_ann": float(row["v20"]),
                "high_volatility_prob": float(row["p_high_vol_5d"]),
                "return20": float(row["ret20"]),
            }
            for row in sliced
        ]
        latest = points[-1]
        volatilities = [p["volatility_20d_ann"] for p in points]
        probabilities = [p["high_volatility_prob"] for p in points]
        returns = [p["return20"] for p in points]
        return {
            "status": "ok" if day <= snapshot.dates[-1] else "stale",
            "requested_as_of": day.isoformat(),
            "actual_as_of": latest["date"],
            "window": len(points),
            "from": points[0]["date"],
            "to": latest["date"],
            "latest": latest,
            "percentiles": {
                "volatility_pressure": _rank(volatilities, latest["volatility_20d_ann"]),
                "high_volatility_prob": _rank(probabilities, latest["high_volatility_prob"]),
                "return20": _rank(returns, latest["return20"]),
            },
            "reference": {
                "volatility_median": _quantile(volatilities, 0.5),
                "volatility_p80": _quantile(volatilities, 0.8),
                "volatility_max": max(volatilities),
                "volatility_min": min(volatilities),
                "high_vol_prob_median": _quantile(probabilities, 0.5),
            },
            "points": points,
            "notice": "分位只描述当前位置在历史区间中的排名，不构成方向预测或下跌概率。",
            "display_notice": DISPLAY_NOTICE,
            "snapshot": self.meta(),
        }


def _rank(values: list[float], current: float) -> float:
    if not values:
        return 0.0
    return sum(1 for v in values if v <= current) / len(values)


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)
