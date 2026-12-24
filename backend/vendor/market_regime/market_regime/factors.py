"""Observable market factors, exported in decimal units."""
from math import isfinite


def describe(row):
    ret, vol, low, high = (float(row[k]) for k in ('ret20','v20','low','cut20'))
    if not all(map(isfinite, (ret, vol, low, high))) or not (0 <= low <= high and vol >= 0):
        raise ValueError('Invalid volatility or return')
    risk = '高' if vol >= high else '低' if vol <= low else '中'
    if risk != row['risk'] or row['trend'] not in ('震荡','上行','下行'):
        raise ValueError('Invalid regime')
    return dict(trend=row['trend'], trend_days=int(row['trend_days']), return20=ret,
                risk_20d=risk, risk_days=int(row['risk_days']), volatility_20d_ann=vol,
                volatility_boundaries=[low, high])
