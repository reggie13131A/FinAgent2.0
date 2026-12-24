"""V3 ten-session direction replay, migrated from research/v3 adapt_run + online_run.

Equal ensemble = mean(M1, M4, M5, M6). Only reads point-in-time data; no network.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.special import expit, logit


def _draws(n, block, seed=2027):
    rng = np.random.default_rng(seed)
    for _ in range(5000):
        lens = rng.geometric(1 / block, int(n / block * 4) + 40)
        while lens.sum() < n:
            lens = np.r_[lens, rng.geometric(1 / block, 50)]
        cum = lens.cumsum()
        k = int(np.searchsorted(cum, n)) + 1
        offs = rng.integers(n, size=k) - np.r_[0, cum[:k - 1]]
        yield (np.arange(n) + np.repeat(offs, lens[:k])[:n]) % n


def _pe_available(pe, ix):
    """Point-in-time PE: a month's value becomes usable only at next month-end."""
    a = pe.loc[:ix[-1]].copy()
    a.index = a.index.to_period('M')
    a.index = (a.index + 1).to_timestamp(how='end').normalize()
    a = a[~a.index.duplicated(keep='last')]
    return a.reindex(ix, method='ffill')


def _factors(x, pe, ix):
    """location / size5 / erp, matching research info/inputs.csv columns."""
    c = x.close
    f = pd.DataFrame(index=ix)
    f['location'] = ((2 * c - x.high - x.low) / (x.high - x.low).replace(0, np.nan)).rolling(10).mean()
    rel = np.log(x.sh000905.where(x.index >= '2007-02-01') / x.sh000016)
    f['size5'] = rel.diff(5)
    f['erp'] = 100 / _pe_available(pe, ix) - x.cn10y.shift(0)
    return f


def _intercept(obs, p, s, group):
    design = np.eye(3)[s] if group else np.zeros((len(s), 0))
    a = np.column_stack([np.ones(len(s)), design])
    coef = np.zeros(a.shape[1])
    penalty = np.eye(len(coef)) / .35 ** 2
    for _ in range(20):
        fit = expit(logit(p) + a @ coef)
        g = .1 * a.T @ (fit - obs) + penalty @ coef
        if max(abs(g)) < 1e-9:
            break
        h = .1 * a.T @ (a * (fit * (1 - fit))[:, None]) + penalty
        coef -= np.linalg.solve(h, g)
    assert max(abs(g)) < 1e-9
    return coef[0] + (coef[1:] if group else np.zeros(3))


def _frozen(x, f, state):
    """Monthly conditional base rates over the three factors (adapt_run.frozen)."""
    y = (x.close.shift(-11) > x.close.shift(-1)).astype(float)
    end = x.index.to_series().shift(-11)
    a = f.loc[:x.index[-1]]

    def rate(ix):
        v = y.loc[ix]
        g = v.groupby(state.loc[ix])
        return ((g.sum() + 100 * v.mean()) / (g.size() + 100)).reindex(range(3), fill_value=v.mean())

    rows = []
    for _, q in a.loc['2015':].groupby(lambda t: t.to_period('M')):
        b = q.index[0]

        def window(n):
            return a.index[(a.index >= b - pd.DateOffset(years=n)) & (end < b)]

        tr = window(3)
        assert end.loc[tr].max() < b and len(tr) >= 600
        st = state.loc[q.index].astype(int)
        train = state.loc[tr].values.astype(int)
        t = y.loc[tr].values
        r = rate(tr)
        o = pd.DataFrame(dict(y=y.loc[q.index].where(end.loc[q.index].notna()),
                              end=end.loc[q.index], B3=t.mean(), M0=st.map(r),
                              state=st, max_end=end.loc[tr].max()))
        vals = f.loc[tr.append(q.index)]
        # pandas 2.3 (original engine) uses percentile(q * 100). Preserve boundary
        # rounding on pandas 3 as bin membership depends on strict comparisons.
        cuts = np.nanpercentile(f.loc[tr].values, [(1 / 3) * 100, (2 / 3) * 100], axis=0)
        bins = (vals > cuts[0]).astype(int) + (vals > cuts[1]).astype(int)
        mean = pd.Series(t).groupby(train).mean().reindex(range(3), fill_value=t.mean()).values
        probs = []
        for k in f:
            cell = 3 * train + bins.loc[tr, k].values
            j = 3 * st.values + bins.loc[q.index, k].values
            count = np.bincount(cell, minlength=9)[j]
            hits = np.bincount(cell, weights=t, minlength=9)[j]
            probs.append(np.clip(o.M0.values + (hits - mean[st.values] * count) / (count + 100), .01, .99))
        o['M1'] = np.mean(probs, axis=0)
        if b.year >= 2016:
            w = .1 * 2 ** ((np.arange(len(t)) - len(t) + 1) / 126)
            updated = (20 * r.values + np.bincount(train, weights=w * t, minlength=3)) / \
                      (20 + np.bincount(train, weights=w, minlength=3))
            o['beta'] = updated[st.values]
            for n in [1, 5]:
                o['r' + str(n)] = st.map(rate(window(n)))
        rows.append(o)
    return pd.concat(rows)


def _monitor(d):
    ref = d.loc['2016':].copy()
    ref = ref[ref.end.notna()]
    if ref.end.max() < pd.Timestamp('2019-01-01'):
        return []
    e = ref.y - ref.M1
    base = e[ref.end < '2019-01-01']
    centered = (base - base.mean()).values

    def path(v, threshold=np.inf):
        up = down = 0.0
        for i, r in enumerate(v):
            if i % 252 == 0:
                up = down = 0.0
            up = max(0.0, up + r - .05)
            down = max(0.0, down - r - .05)
            yield abs(up - down)
            if max(up, down) > threshold:
                up = down = 0.0

    threshold = np.quantile([max(path(centered[j[:252]])) for j in _draws(len(base), 40)], .95)
    dates = ref.end[ref.end >= '2019-01-01']
    return list(dates[np.array(list(path(e.loc[dates.index], threshold))) > threshold])


def _combine(d, x, alerts):
    rows = []
    for _, q in d.loc['2016':].groupby(lambda t: t.to_period('M')):
        b = q.index[0]
        past = d[d.end < b].tail(252)
        assert past.end.max() < b and len(past) > 200
        o = q.copy()
        for k in ['M2', 'M3']:
            shift = _intercept(past.y.values, past.M1.values, past.state.values, k == 'M3')
            o[k] = expit(logit(q.M1) + shift[q.state.values])
        active = any(0 < x.index.get_loc(b) - x.index.get_loc(a) <= 126 for a in alerts if a < b)
        o['active'] = active
        adj = q.M1 - q.M0
        o['M4'] = q.beta + adj
        o['M5'] = q.r1 + adj if active else q.M1
        o['M6'] = (q.r1 + q.M0 + q.r5) / 3 + adj
        for k in ['M4', 'M5', 'M6']:
            o[k] = o[k].clip(.01, .99)
        rows.append(o)
    return pd.concat(rows)


def direction(x, pe, state, day):
    """Return DataFrame(date, direction_prob, direction_b0) for 2016..day.

    x: CSI300 frame with close/high/low, sh000905, sh000016 and forward-shifted cn10y.
    state: risk-state Series aligned to x.index with values in {0,1,2}.
    """
    ix = x.index
    f = _factors(x, pe, ix)
    d = _frozen(x, f, state)
    alerts = _monitor(d)
    out = _combine(d, x, alerts)
    out = out.loc['2016':]
    out['equal'] = out[['M1', 'M4', 'M5', 'M6']].mean(axis=1)
    end = x.index.to_series().shift(-11)
    y = (x.close.shift(-11) > x.close.shift(-1)).astype(float)
    hist = y.loc['2011':]
    hend = end.loc['2011':]
    # b0: full-history base rate from 2011, computed once per month (ten_run.replay).
    b0 = []
    for _, q in out.groupby(lambda t: t.to_period('M')):
        b = q.index[0]
        b0.extend([float(hist[(hend < b) & hist.notna()].mean())] * len(q))
    out['b0'] = b0
    frame = out[['equal', 'b0']].rename(columns={'equal': 'direction_prob', 'b0': 'direction_b0'})
    frame = frame[frame.index <= pd.Timestamp(day)]
    return frame.rename_axis('date').reset_index()
