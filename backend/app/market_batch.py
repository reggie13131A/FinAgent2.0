"""命令行入口：收盘后更新大盘量化快照。

用法（backend 目录、激活 venv 后）：
    ./.venv/Scripts/python.exe -m app.market_batch
    ./.venv/Scripts/python.exe -m app.market_batch --day 2026-12-23

建议交给系统定时任务在北京时间 18 点后单实例执行；失败保留上一版快照。
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import load_settings
from .market_snapshot import SnapshotUpdateError, update_market_snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="更新沪深300 大盘量化快照")
    parser.add_argument("--day", help="目标交易日（YYYY-MM-DD）；缺省取最近一个已收盘交易日")
    args = parser.parse_args(argv)
    settings = load_settings()
    try:
        summary = update_market_snapshot(settings, day=args.day)
    except SnapshotUpdateError as exc:
        print(json.dumps({"ok": False, "error": exc.message, "notes": exc.notes}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
