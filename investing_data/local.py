"""Stock prices from the offline folder first; investing.com is asked only when a stock is not saved there.

    from investing_data.local import closes
    s = closes("AAPL")      # pd.Series of daily closes, from data/stocks/AAPL.csv

If the file is missing, one online fetch is tried and saved for next time. With no internet (or no `curl_cffi`) a
clear `StockUnavailable` is raised instead of hanging. Pass online=False to never go online.
"""
import csv
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
STOCKS = ROOT / 'data/stocks'


class StockUnavailable(Exception):
    pass


def path(ticker: str) -> Path:
    return STOCKS / f"{ticker.strip().upper().replace('/', '-')}.csv"


def saved(ticker: str) -> bool:
    return path(ticker).is_file()


def closes(ticker: str, *, online: bool = True, years: int = 35) -> pd.Series:
    ticker = ticker.strip().upper().replace('/', '-')
    if not saved(ticker):
        if not online:
            raise StockUnavailable(f"{ticker} is not in {STOCKS} and online lookup is off")
        try:
            from . import download   # imported only now, so reading saved files needs no curl_cffi
            download.OUT = STOCKS
            row = download.fetch(ticker, years)
        except ImportError as exc:
            raise StockUnavailable(f"{ticker} is not saved and curl_cffi is not installed ({exc})") from exc
        if row["status"] != "ok":
            raise StockUnavailable(f"{ticker} is not saved and could not be fetched: {row['status']} {row['note']}")
    with path(ticker).open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    return pd.Series([float(r["Close"]) for r in rows], index=pd.to_datetime([r["Date"] for r in rows]))
