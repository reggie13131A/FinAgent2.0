"""Offline V3 snapshot reader. No research imports or network I/O."""
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import csv

CST = timezone(timedelta(hours=8))
COLUMNS = ('date','trend','trend_days','ret20','risk','risk_days','v20','low','cut20',
           'cut5','hL','hM','hH','p_high_vol_5d','baseline_5d',
           'direction_prob','direction_b0')


def cutoff(as_of):
    if isinstance(as_of, str):
        if len(as_of) == 10:
            return date.fromisoformat(as_of)
        as_of = datetime.fromisoformat(as_of)
    if isinstance(as_of, datetime):
        local = as_of.astimezone(CST) if as_of.tzinfo else as_of
        return local.date() - timedelta(days=int(local.hour < 18))
    if isinstance(as_of, date):
        return as_of
    raise TypeError('Expected date, datetime or ISO date/time')


class Snapshot:
    def __init__(self, path):
        with Path(path).open(encoding='utf-8-sig', newline='') as fp:
            reader = csv.DictReader(fp)
            if tuple(reader.fieldnames or ()) not in (COLUMNS, COLUMNS[:-2]):
                raise ValueError('Unexpected snapshot schema')
            self.rows = list(reader)
        self.dates = [date.fromisoformat(row['date']) for row in self.rows]
        if not self.rows or self.dates != sorted(set(self.dates)):
            raise ValueError('Snapshot is empty or dates are unordered or duplicated')

    def lookup(self, day):
        i = bisect_right(self.dates, day)
        return self.rows[i-1] if i else None
