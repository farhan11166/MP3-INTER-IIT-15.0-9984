"""Prices from the offline folders first; investing.com is asked only when a symbol is not saved there.

    from investing_data.local import closes
    s = closes("AAPL")                 # pd.Series of daily closes, from data/stocks/AAPL.csv
    b = closes("BTC", kind="crypto")   # from data/crypto/BTC.csv

If the file is missing, one online fetch is tried and saved for next time. With no internet (or no `curl_cffi`) a
clear `StockUnavailable` is raised instead of hanging. Pass online=False to never go online."""
import csv
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
STOCKS = ROOT / 'data/stocks'
CRYPTO = ROOT / 'data/crypto'


class StockUnavailable(Exception):
    pass


def _folder(kind: str) -> Path:
    if kind not in ('stock', 'crypto'):
        raise ValueError("kind must be 'stock' or 'crypto'")
    return STOCKS if kind == 'stock' else CRYPTO


def _clean(ticker: str) -> str:
    return ticker.strip().upper().replace('/', '-')


def path(ticker: str, kind: str = 'stock') -> Path:
    return _folder(kind) / f"{_clean(ticker)}.csv"


def saved(ticker: str, kind: str = 'stock') -> bool:
    return path(ticker, kind).is_file()


def closes(ticker: str, *, online: bool = True, years: int | None = None, kind: str = 'stock') -> pd.Series:
    ticker, folder = _clean(ticker), _folder(kind)
    if not saved(ticker, kind):
        if not online:
            raise StockUnavailable(f"{ticker} is not in {folder} and online lookup is off")
        try:
            if kind == 'stock':
                from . import download as source   # imported only now, so reading saved files needs no curl_cffi
                years = years or 35
            else:
                from . import crypto as source
                years = years or source.DEFAULT_YEARS
            source.OUT = folder
            row = source.fetch(ticker, years)
        except ImportError as exc:
            raise StockUnavailable(f"{ticker} is not saved and curl_cffi is not installed ({exc})") from exc
        if row["status"] != "ok":
            raise StockUnavailable(f"{ticker} is not saved and could not be fetched: {row['status']} {row['note']}")
    with path(ticker, kind).open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    return pd.Series([float(r["Close"]) for r in rows], index=pd.to_datetime([r["Date"] for r in rows]))
