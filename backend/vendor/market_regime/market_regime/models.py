"""Decode frozen HMM and logistic predictions. No fitting at query time."""
from math import isfinite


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
                                        threshold_ann=threshold))
