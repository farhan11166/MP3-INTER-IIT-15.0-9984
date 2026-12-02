"""Observed daily crypto closes, replayed at calendar month ends.

The files are data/crypto/<SYMBOL>.csv (Date,Close in US dollars), written by `python -m investing_data.crypto`.
A coin pays no income, so the price change is its whole return: the series is reported as total return and sits
beside total-return funds and the S&P 500 total return without a basis mismatch.

A month counts only when it is complete: its last close falls within MONTH_END_TOLERANCE days of the calendar month
end. The month of the latest close is dropped until that month is over, and a month with a hole at its end is a gap.
"""

import csv
import re
from datetime import date, timedelta
from functools import lru_cache
from math import isfinite
from pathlib import Path

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end
from backtest.sources.french import shift_month_end

FOLDER = "crypto"
SOURCE = "investing.com daily closes (USD), month-end"
MONTH_END_TOLERANCE = timedelta(days=3)
_SYMBOL = re.compile(r"^[A-Z0-9]{1,15}$")


def download_hint(symbol: str) -> str:
    return f"Download it with: python -m investing_data.crypto --symbols {symbol}"


class CryptoPrices:
    def __init__(self, folder: Path):
        self.folder = folder

    def symbol(self, request: AssetRequest) -> str:
        symbol = (request.identifier or "").strip().upper()
        if not symbol:
            raise HistoryUnavailable("unknown_identifier", "Enter the coin symbol, for example BTC or ETH.")
        if not _SYMBOL.match(symbol):
            raise HistoryUnavailable("unknown_identifier", f"{symbol!r} is not a coin symbol (letters and digits only).")
        return symbol

    def levels(self, request: AssetRequest) -> dict[date, float]:
        symbol = self.symbol(request)
        path = self.folder / f"{symbol}.csv"
        if not path.is_file():
            raise HistoryUnavailable("data_missing", f"No saved prices for {symbol}. {download_hint(symbol)}")
        return _month_ends(path, path.stat().st_mtime_ns)

    def monthly_return_dates(self, request: AssetRequest, end: date):
        levels = self.levels(request)
        return (day for day in levels if day <= end and shift_month_end(day, -1) in levels)

    def history(self, request: AssetRequest, start: date, end: date,
                frequency: str | None = None) -> HistoricalSeries:
        if frequency not in (None, "monthly"):
            raise HistoryUnavailable("unsupported_frequency", "Crypto history is replayed at month ends.")
        symbol = self.symbol(request)
        levels = self.levels(request)
        if not levels:
            raise HistoryUnavailable("insufficient_history", f"{symbol} has no complete month of prices yet.")
        first = month_end(start)
        last = month_end(end) if end == month_end(end) else shift_month_end(end, -1)
        if last <= first:
            raise HistoryUnavailable("insufficient_history", "Crypto history requires two completed months.")
        if first < min(levels) or last > max(levels):
            raise HistoryUnavailable("partial_coverage", f"{symbol} prices cover {min(levels)} through {max(levels)}.")
        points = tuple(sorted((day, price) for day, price in levels.items() if first <= day <= last))
        if not points or points[0][0] != first or points[-1][0] != last:
            raise HistoryUnavailable("history_gap", f"{symbol} has a missing month at a requested boundary.")
        return HistoricalSeries(request, "monthly", "total_return", f"{SOURCE} ({symbol})", points,
                                mapping={"coin": symbol, "observation": "last close of the month",
                                         "income": "none: the price change is the whole return"})


@lru_cache(maxsize=256)
def _month_ends(path: Path, _modified: int) -> dict[date, float]:
    """The last positive close of every complete calendar month in one coin file."""
    last_close: dict[date, tuple[date, float]] = {}
    latest = None
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            try:
                day, price = date.fromisoformat(row["Date"].strip()), float(row["Close"])
            except (KeyError, TypeError, ValueError):
                continue
            if not isfinite(price) or price <= 0:
                continue
            latest = day if latest is None else max(latest, day)
            key = month_end(day)
            if key not in last_close or day > last_close[key][0]:
                last_close[key] = (day, price)
    return {key: price for key, (day, price) in sorted(last_close.items())
            if key - day <= MONTH_END_TOLERANCE and latest >= key}


def build(data_dir: Path, dependencies: dict) -> CryptoPrices:
    return CryptoPrices(data_dir / FOLDER)
