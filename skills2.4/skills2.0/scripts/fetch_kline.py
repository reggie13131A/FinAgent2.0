#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
公开行情数据获取脚本（研报写作 Skill 配套工具）

用途：
    从公开、无需登录的行情接口获取标的与基准的日线收盘价，落成 CSV，
    供 risk_metrics.py 计算风险收益指标。

    【合规边界】本脚本只访问公开市场数据接口（腾讯财经 web.ifzq.gtimg.cn
    的公开行情接口），不绕过任何付费墙、不伪造凭证、不规避访问控制。
    若目标数据受付费/授权保护，请改用有授权的数据源（Wind 等），
    不得通过爬虫规避。

数据来源：
    腾讯财经公开行情接口（前复权日线）。
    注意：此为第三方公开接口，字段与可用性可能变化，使用前先自行验证；
    正式研报中的数据仍须以 Wind / 交易所一手数据为准，本脚本仅作测算辅助。

用法：
    python fetch_kline.py --code sz002261 --name 拓维信息 --out 拓维信息.csv
    python fetch_kline.py --code sh000300 --name 沪深300 --out 沪深300.csv --index
"""

import argparse
import json
import urllib.request


def fetch(code, name, out, is_index=False):
    # 指数用普通日线（不复权），个股用前复权
    kind = "" if is_index else "qfq"
    url = (f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
           f"?param={code},day,2023-12-01,2026-12-09,800,{kind}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    d = json.load(urllib.request.urlopen(req, timeout=30))
    node = d["data"][code]
    key = "qfqday" if (not is_index and "qfqday" in node) else "day"
    arr = node[key]
    rows = [(r[0], r[2]) for r in arr]  # date, close
    with open(out, "w", encoding="utf-8") as f:
        for dt, cl in rows:
            f.write(f"{dt} {cl}\n")
    print(f"已写入 {out}：{len(rows)} 行，{rows[0][0]} ~ {rows[-1][0]}，末收盘 {rows[-1][1]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True, help="证券代码，如 sz002261 / sh000300")
    ap.add_argument("--name", required=True, help="标的名称（仅用于提示）")
    ap.add_argument("--out", required=True, help="输出 CSV 路径")
    ap.add_argument("--index", action="store_true", help="指数（不复权）")
    args = ap.parse_args()
    fetch(args.code, args.name, args.out, is_index=args.index)


if __name__ == "__main__":
    main()
