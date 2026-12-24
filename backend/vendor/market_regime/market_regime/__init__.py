"""Public read-only API for historical replay."""
from .infra import Snapshot, cutoff
from .factors import describe
from .models import predictions


class MarketReplay:
    def __init__(self, path):
        self._snapshot = Snapshot(path)

    def get(self, as_of):
        day = cutoff(as_of)
        row = self._snapshot.lookup(day)
        end = self._snapshot.dates[-1]
        meta = dict(index='000300', validation_status='diagnostic_only',
                    snapshot_end=end.isoformat(), mode='historical_replay')
        if row is None:
            return dict(meta, status='no_data')
        return dict(meta, status='stale' if day > end else 'ok',
                    as_of=row['date']+'T18:00:00+08:00', **describe(row), **predictions(row))
