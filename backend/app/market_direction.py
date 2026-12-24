"""为原版 v3 引擎准备四个附加输入，历史数据来自交付夹具。"""
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
import math

from .config import PROJECT_ROOT
from .regime import ensure_vendor_importable
from .adapters.csi300 import akshare_index_bars, tencent_index_bars

SEED = PROJECT_ROOT / "backend/vendor/market_engine/fixtures"


def _save(frame, dest, **kwargs):
    dest.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        frame.to_csv(tmp, **kwargs)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def _series(root, name, key):
    import pandas as pd
    path = root / name
    return pd.read_csv(path if path.exists() else SEED / name, index_col="date",
                       parse_dates=True)[key].dropna().astype(float)


def _refresh(root, day, sessions):
    import pandas as pd
    import akshare as ak

    for code in ("sh000905", "sh000016"):
        old = _series(root, code + ".csv", "close")
        if old.index.max() >= day:
            continue
        try:
            bars = akshare_index_bars(code)
            if bars[-1].day < day.date():
                raise ValueError("行情滞后")
        except Exception:
            bars = tencent_index_bars(old.index[-1].date(), day.date(), code)
        additions = {}
        for bar in bars:
            dt = pd.Timestamp(bar.day)
            if dt == old.index[-1] and abs(bar.close / old.iloc[-1] - 1) > .0001:
                raise ValueError(f"{code} 接续日冲突")
            if old.index[-1] < dt <= day and math.isfinite(bar.close) and bar.close > 0:
                additions[dt] = bar.close
        if day not in additions:
            raise ValueError(f"{code} 行情未更新")
        updated = pd.concat([old, pd.Series(additions)]).sort_index()
        if not sessions[sessions >= "2007-02-01"].isin(updated.index).all():
            raise ValueError(f"{code} 缺少交易日")
        _save(updated, root / (code + ".csv"), index_label="date", header=["close"])

    # 原方向模型按交易日延迟两日使用国债收益率，月度 PE 到下月末才可用。
    rates = _series(root, "yields.csv", "cn10y")
    if rates.index.max() < sessions[-3]:
        frame = ak.bond_zh_us_yield_em(start_date=rates.index.max().strftime("%Y%m%d"))
        new = frame.set_index(pd.to_datetime(frame["日期"]))["中国国债收益率10年"].dropna()
        updated = pd.concat([rates, new[(new.index > rates.index.max()) & (new.index <= day)]]).sort_index()
        if updated.index.has_duplicates:
            raise ValueError("国债收益率日期重复")
        _save(updated, root / "yields.csv", index_label="date", header=["cn10y"])

    pe = _series(root, "pe.csv", "pe_ttm")
    # 当月最后一个已结算交易日可能继续变化，直到下月再冻结月末值。
    month = day.to_period("M")
    if pe.index.max().to_period("M") < month:
        frame = ak.stock_index_pe_lg(symbol="沪深300")
        new = frame.set_index(pd.to_datetime(frame["日期"]))["滚动市盈率"].dropna().sort_index()
        new = new[(new.index <= day) & (new.index > pe.index.max()) & (new > 0)]
        all_pe = pd.concat([pe, new])
        updated = all_pe.groupby(all_pe.index.to_period("M")).tail(1)
        _save(updated, root / "pe.csv", index_label="date", header=["pe_ttm"])


def direction_inputs(cache: Path, target: date, *, refresh=True):
    import pandas as pd
    ensure_vendor_importable()
    from market_engine import load

    day = pd.Timestamp(target)
    root = cache / "direction"
    x = load(cache / "engine_prices.csv", cache / "engine_calendar.csv", target)
    if refresh:
        _refresh(root, day, x.index)


    def source(name):
        return root / name if (root / name).exists() else SEED / name

    pe = _series(root, "pe.csv", "pe_ttm").loc[:day]
    last_required = day.to_period("M") - (1 if day.is_month_end else 2)
    required = x.index[x.index.to_period("M") == last_required]
    if not len(required) or required.max() not in pe.index or not (pe > 0).all():
        raise ValueError("缺少已可用的月末 PE")
    return dict(pe=source("pe.csv"), sh000905=source("sh000905.csv"),
                sh000016=source("sh000016.csv"), yields=source("yields.csv"))
