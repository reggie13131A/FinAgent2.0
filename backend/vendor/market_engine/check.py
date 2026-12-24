"""Run from unpacked distribution root."""
from pathlib import Path
from tempfile import TemporaryDirectory
import pandas as pd
from market_engine import update
from market_regime import MarketReplay

with TemporaryDirectory() as temp:
    dest = Path(temp)/'snapshot.csv'
    args = ('fixtures/prices.csv', 'fixtures/calendar.csv', '2026-12-22', dest)
    update(*args)
    actual = pd.read_csv(dest)
    expected = pd.read_csv('fixtures/expected.csv')
    pd.testing.assert_frame_equal(actual, expected, rtol=0, atol=1e-9)
    before = dest.read_bytes()
    try:
        update(pd.read_csv(args[0]).iloc[:-1], *args[1:])
    except ValueError:
        pass
    else:
        raise AssertionError('Missing day accepted')
    assert dest.read_bytes() == before
    assert MarketReplay(dest).get('2026-12-23')['status'] == 'stale'
    print('PASS', actual.shape, 'history, missing day, previous snapshot, stale')
