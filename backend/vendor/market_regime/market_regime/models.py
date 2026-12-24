"""Decode frozen HMM, logistic and direction predictions. No fitting at query time."""
from math import isfinite


def _direction(row):
    """10-session CSI300 direction ensemble. Reference-only; not statistically significant."""
    raw = [row.get('direction_prob'), row.get('direction_b0')]
    if any(v is None or v == '' for v in raw):
        return None
    p, b = float(raw[0]), float(raw[1])
    if not all(0 <= v <= 1 for v in (p, b)):
        return None
    return dict(probability=p, base_rate=b, horizon='10_sessions', reference_only=True,
                note=('10日方向等权组合(M1/M4/M5/M6)，2016-2026回测命中率约56.1%、'
                      '相对基准未达统计显著，仅供参考，不构成交易建议。'))


def predictions(row):
    probs = [float(row['h'+k]) for k in 'LMH']
    p, base, threshold = (float(row[k]) for k in ('p_high_vol_5d','baseline_5d','cut5'))
    if not all(0 <= v <= 1 for v in [*probs, p, base]) or abs(sum(probs)-1) > 1e-8:
        raise ValueError('Invalid probabilities')
    if not isfinite(threshold) or threshold <= 0:
        raise ValueError('Invalid risk threshold')
    return dict(hmm=dict(state='低中高'[probs.index(max(probs))], uncertain=max(probs)<.6,
                         low_mid_high=probs),
                high_volatility_5d=dict(probability=p, historical_rate=base,
                                        threshold_ann=threshold),
                direction_10d=_direction(row))
