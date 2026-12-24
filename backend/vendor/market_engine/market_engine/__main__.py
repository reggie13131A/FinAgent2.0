import argparse
import json
from datetime import datetime
from market_regime.infra import CST, cutoff
from . import update


def main():
    parser = argparse.ArgumentParser()
    provider = parser.add_mutually_exclusive_group(required=True)
    provider.add_argument('--prices')
    provider.add_argument('--sina', action='store_true')
    parser.add_argument('--calendar')
    parser.add_argument('--day')
    parser.add_argument('--output', required=True)
    parser.add_argument('--pe', help='csi300_pe_monthly.csv path (enables 10d direction)')
    parser.add_argument('--sh000905', help='CSI 500 daily close path')
    parser.add_argument('--sh000016', help='SSE 50 daily close path')
    parser.add_argument('--yields', help='china_yield_daily.csv path')
    args = parser.parse_args()
    data, cal, day = args.prices, args.calendar, args.day
    if args.sina:
        import akshare as ak
        if cal is None:
            cal = ak.calendar_trade_date_hist_sina()
            if not day:
                today = cutoff(datetime.now(CST)).isoformat()
                days = cal.trade_date.astype(str)
                if days.max() < today:
                    parser.error('Calendar coverage ended. Supply an explicit day.')
                day = days[days <= today].max()
        data = ak.index_zh_daily_sina(symbol='sh000300')
    if cal is None or not day:
        parser.error('Local inputs require --calendar and --day')
    print(json.dumps(update(data, cal, day, args.output,
                            pe=args.pe, sh000905=args.sh000905,
                            sh000016=args.sh000016, yields=args.yields),
                     allow_nan=False, ensure_ascii=False))


if __name__ == '__main__':
    main()
