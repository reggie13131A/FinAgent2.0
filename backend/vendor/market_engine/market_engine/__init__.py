"""End-of-day CSI 300 risk model. Inputs must include the 2005 warm-up."""
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from market_regime import MarketReplay
from market_regime.infra import COLUMNS, CST, cutoff
from .core import observed, one


def load(prices, calendar, day):
    def dates(values):
        ix = pd.DatetimeIndex(pd.to_datetime(values, format='%Y-%m-%d', errors='raise'))
        if ix.hasnans or not ix.is_unique or not ix.is_monotonic_increasing:
            raise ValueError('Invalid or unordered dates')
        return ix

    end = pd.Timestamp(day)
    if end < pd.Timestamp('2016-01-04') or end > pd.Timestamp(cutoff(datetime.now(CST))):
        raise ValueError('Outside supported end-of-day range')
    cal = calendar if isinstance(calendar, pd.DataFrame) else pd.read_csv(calendar)
    ix = dates(cal['trade_date'])
    ix = ix[(ix.year >= 2005) & (ix <= end)]
    if ix.empty or ix[0] != pd.Timestamp('2005-01-04') or ix[-1] != end:
        raise ValueError('Expected trading day missing from calendar')
    x = pd.read_csv(prices) if not isinstance(prices, pd.DataFrame) else prices.copy()
    x.index = dates(x.pop('date'))
    x = x.loc['2005-01-01':end, ['high','low','close']].astype(float)
    if not x.index.equals(ix):
        raise ValueError('Prices must match the supplied trading calendar exactly')
    if not np.isfinite(x.values).all() or (x.low <= 0).any() or not x.close.between(x.low,x.high).all():
        raise ValueError('Invalid high, low or close')
    return x


def compute(x):
    d = observed(x)
    obs = pd.DataFrame(dict(dayret=np.log(x.close).diff(), spread=np.log(x.high/x.low))).dropna()
    h = pd.concat([one(obs, y, 1)[0] for y in d.index.year.unique()])
    d = d.join(h)
    features = np.log(d[['v5','v20']]).join(h[['hL','hH']])
    ends = d.index.to_series().shift(-5)
    target = (d.v5.shift(-5) > d.cut5).astype(float).where(ends.notna())
    out = []
    for _, group in d.loc['2016':].groupby(lambda t: t.to_period('M')):
        train = features.loc[ends < group.index[0]]
        y = target.loc[train.index]
        if len(y) < 1000 or y.isna().any():
            raise ValueError('Insufficient settled observations')
        mu, sd = train.mean(), train.std(ddof=0)
        def norm(frame):
            return ((frame-mu)/sd).clip(-4,4)
        model = LogisticRegression(C=100/len(y), tol=1e-8, max_iter=500)
        model.fit(norm(train), y)
        q = group.copy()
        q['p_high_vol_5d'] = model.predict_proba(norm(features.loc[q.index]))[:,1]
        q['baseline_5d'] = y.mean()
        out.append(q)
    return pd.concat(out).rename_axis('date').reset_index()[list(COLUMNS)]


def update(prices, calendar, day, output):
    """Run one batch. Keep the previous output intact on errors."""
    dest = Path(output)
    if any(dest.resolve() == Path(p).resolve() for p in (prices, calendar) if isinstance(p, (str, Path))):
        raise ValueError('Output must be separate from inputs')
    x = load(prices, calendar, day)
    frame = compute(x)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=dest.parent, delete=False) as fp:
        tmp = Path(fp.name)
    try:
        frame.to_csv(tmp, index=False)
        api = MarketReplay(tmp)
        for dt in frame.date:
            api.get(dt.date())
        result = api.get(day)
        if result['status'] != 'ok' or result['as_of'][:10] != day:
            raise ValueError('Unexpected snapshot date')
        if dest.exists() and MarketReplay(dest).get(day)['snapshot_end'] > day:
            raise ValueError('Refusing to roll back the existing snapshot')
        tmp.replace(dest)
        return result
    finally:
        tmp.unlink(missing_ok=True)
