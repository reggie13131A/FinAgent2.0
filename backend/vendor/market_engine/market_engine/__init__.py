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
from .direction import direction

_DIR_COLS = ('sh000905', 'sh000016', 'cn10y')


def _frame(path, ix):
    return pd.read_csv(path, index_col='date', parse_dates=True).reindex(ix)


def enrich(x, ix, sh000905, sh000016, yields):
    """Attach the extra series the direction model needs (mirrors research inputs())."""
    for key, path in (('sh000905', sh000905), ('sh000016', sh000016)):
        x[key] = _frame(path, ix).close.astype(float)
    rates = _frame(yields, ix)[['cn10y']].ffill(limit=5).shift(2)
    x['cn10y'] = rates['cn10y']
    if not x.loc['2007-02-01':, ['sh000905', 'sh000016']].notna().all().all() or \
            (x.loc['2007-02-01':, ['sh000905', 'sh000016']] <= 0).any().any():
        raise ValueError('Invalid mid-cap index closes')
    if not x.loc['2008':, 'cn10y'].notna().all():
        raise ValueError('Invalid cn10y yield')
    return x


def load(prices, calendar, day, *, sh000905=None, sh000016=None, yields=None):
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
    has = [p is not None for p in (sh000905, sh000016, yields)]
    if any(has) and not all(has):
        raise ValueError('Direction inputs must be supplied together')
    if all(has):
        enrich(x, ix, sh000905, sh000016, yields)
    return x


def compute(x, day, *, pe=None):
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
    frame = pd.concat(out).rename_axis('date').reset_index()
    if pe is not None:
        if not all(c in x.columns for c in _DIR_COLS):
            raise ValueError('Direction PE supplied without mid-cap/yield inputs')
        state = d['risk'].map({'低': 0, '中': 1, '高': 2}).reindex(x.index)
        dir_df = direction(x, pe, state, day)
        frame = frame.merge(dir_df, on='date', how='left')
        if frame['direction_prob'].isna().any():
            raise ValueError('Direction prediction missing for in-range dates')
    else:
        frame['direction_prob'] = np.nan
        frame['direction_b0'] = np.nan
    return frame[list(COLUMNS)]


def update(prices, calendar, day, output, *, pe=None, sh000905=None, sh000016=None, yields=None):
    """Run one batch. Keep the previous output intact on errors."""
    dest = Path(output)
    inputs = [p for p in (prices, calendar, pe, sh000905, sh000016, yields)
              if isinstance(p, (str, Path))]
    if any(dest.resolve() == Path(p).resolve() for p in inputs):
        raise ValueError('Output must be separate from inputs')
    x = load(prices, calendar, day, sh000905=sh000905, sh000016=sh000016, yields=yields)
    pe_series = None
    if pe is not None:
        pe_series = pd.read_csv(pe, index_col='date', parse_dates=True)['pe_ttm']
        if not pe_series.index.is_monotonic_increasing or pe_series.isna().any():
            raise ValueError('Invalid PE series')
    frame = compute(x, day, pe=pe_series)
    # A risk-only update may keep same-date historical predictions, never
    # forward-fill a missing signal or roll the snapshot back.
    if pe is None and dest.exists():
        previous = pd.read_csv(dest, index_col='date', parse_dates=True)
        for field in ('direction_prob', 'direction_b0'):
            if field in previous:
                frame[field] = frame.date.map(previous[field])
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
