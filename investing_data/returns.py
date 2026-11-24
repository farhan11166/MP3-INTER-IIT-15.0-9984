"""Buy & hold total return % over fixed lookback periods (copied from Stocktry's backtest.py)."""
import pandas as pd
from pandas.tseries.offsets import DateOffset

PERIODS = [
    ("1W", DateOffset(weeks=1)), ("1M", DateOffset(months=1)), ("2M", DateOffset(months=2)),
    ("3M", DateOffset(months=3)), ("6M", DateOffset(months=6)), ("9M", DateOffset(months=9)),
    ("12M", DateOffset(months=12)), ("2Y", DateOffset(years=2)), ("3Y", DateOffset(years=3)),
    ("5Y", DateOffset(years=5)), ("10Y", DateOffset(years=10)), ("15Y", DateOffset(years=15)),
    ("20Y", DateOffset(years=20)), ("30Y", DateOffset(years=30)), ("50Y", DateOffset(years=50)),
]
PERIOD_NAMES = [p for p, _ in PERIODS]


def returns(closes: pd.Series) -> dict:
    last_date, last = closes.index[-1], closes.iloc[-1]
    out = {"latest_price": round(float(last), 4), "latest_date": last_date.strftime("%Y-%m-%d")}
    for name, off in PERIODS:
        target = last_date - off
        # need data on/before the start date, else history is too short -> N/A
        if closes.index[0] > target + pd.Timedelta(days=5):
            out[name] = None
            continue
        start = closes.loc[:target].iloc[-1] if closes.index[0] <= target else closes.iloc[0]
        out[name] = round(float(last / start - 1) * 100, 2)
    return out
