"""A listed US stock's history: its own saved month-end prices when there are enough of them, otherwise the
Fama–French industry portfolio its SIC code maps to.

Own prices are data/stocks/<TICKER>.csv (Date,Close; split-adjusted daily closes written by
`python -m investing_data.download`). They are price only: dividends are not included, so the stock's return is
understated by its yield, and the series is reported as price_return. A stock with fewer than MIN_OWN_MONTHS complete
months of prices (a recent listing, or no file) falls back to its industry, a total-return stand-in."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property, lru_cache
from math import isfinite
from pathlib import Path
from typing import Protocol

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, Provider, month_end
from backtest.sources.french import shift_month_end

STOCK_FOLDER = "stocks"
MIN_OWN_MONTHS = 37   # three years of monthly returns: enough for the 1- and 3-year windows
TICKER_FILE = "cik_ticker_sic.csv"
TICKER_FIELDS = ("cik", "name", "ticker", "exchange", "sic", "sicDescription")
EXCHANGES = {"NYSE", "NASDAQ"}
# SEC identifiers for special entities and products outside the operating stock universe.
NON_OPERATING_CODES = {"6189", "6770", "8880", "8888", "9721", "9995", "9999"}


class IndustryLookup(Provider, Protocol):
    def classify_sic(self, sic: str) -> str | None: ...
    def history_end(self) -> date: ...
    def monthly_return_dates(self, request: AssetRequest, end: date): ...


@dataclass(frozen=True)
class Listing:
    ticker: str
    issuer: str
    cik: str
    exchange: str
    sic: str
    sic_description: str


def _ticker_key(symbol: str) -> str:
    return symbol.strip().upper().replace(".", "-").replace("/", "-")


def _read_listings(path: Path) -> dict[str, Listing]:
    listings: dict[str, Listing] = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True, restval="")
            if not reader.fieldnames or any(name not in reader.fieldnames for name in TICKER_FIELDS):
                raise HistoryUnavailable("invalid_source", f"{path.name} has unexpected column headers")
            for row in reader:
                ticker = row["ticker"].strip().upper()
                cik = row["cik"].strip()
                sic = row["sic"].strip()
                key = _ticker_key(ticker)
                if not key or not re.fullmatch(r"[0-9]{1,10}", cik) or int(cik) == 0:
                    raise HistoryUnavailable(
                        "invalid_source", f"{path.name} has an invalid ticker or CIK at line {reader.line_num}"
                    )
                if key in listings:
                    raise HistoryUnavailable("invalid_source", f"{path.name} has an ambiguous ticker {ticker}")
                listings[key] = Listing(
                    ticker=ticker,
                    issuer=row["name"].strip(),
                    cik=cik.zfill(10),
                    exchange=row["exchange"].strip(),
                    sic=sic.zfill(4) if re.fullmatch(r"[0-9]{1,4}", sic) else "",
                    sic_description=row["sicDescription"].strip(),
                )
    except OSError as exc:
        raise HistoryUnavailable("missing_source", f"Cannot read {path.name}: {exc.strerror}") from exc
    except (UnicodeError, csv.Error) as exc:
        raise HistoryUnavailable("invalid_source", f"{path.name}: {exc}") from exc
    if not listings:
        raise HistoryUnavailable("invalid_source", f"{path.name} contains no listings")
    return listings


class ListedEquityProvider:
    def __init__(self, data_dir: Path, industries: IndustryLookup):
        self._data_dir = data_dir / "equity"
        self._stocks = data_dir / STOCK_FOLDER
        self._industries = industries

    def own_levels(self, identifier: str) -> dict[date, float] | None:
        """The stock's own month-end closes, or None when it has no saved prices or too few months of them."""
        from backtest.providers.crypto.coins import _month_ends   # the same Date,Close files and month-end rule
        ticker = _ticker_key(identifier)
        if not re.fullmatch(r"[A-Z0-9]+(?:[-.][A-Z0-9]+)*", ticker):
            return None
        path = self._stocks / f"{ticker}.csv"
        if not path.is_file():
            return None
        levels = _month_ends(path, path.stat().st_mtime_ns)
        # the latest unbroken run of months: a hole in the file ends the usable history before it
        days = sorted(levels)
        first = len(days) - 1
        while first > 0 and shift_month_end(days[first], -1) == days[first - 1]:
            first -= 1
        run = {day: levels[day] for day in days[first:]}
        return run if len(run) >= MIN_OWN_MONTHS else None

    def _own_history(self, request: AssetRequest, levels: dict[date, float], start: date, end: date) -> HistoricalSeries:
        ticker = _ticker_key(request.identifier)
        first = month_end(start)
        last = month_end(end) if end == month_end(end) else shift_month_end(end, -1)
        if first < min(levels) or last > max(levels):
            raise HistoryUnavailable("partial_coverage", f"{ticker} prices cover {min(levels)} through {max(levels)}.")
        points = tuple((day, levels[day]) for day in sorted(levels) if first <= day <= last)
        try:
            mapping = self.resolve(request)
        except HistoryUnavailable:   # not in the listing snapshot: the prices still stand on their own
            mapping = {"ticker": ticker}
        return HistoricalSeries(request, "monthly", "price_return",
                                f"{ticker} own month-end closes (investing.com), price only", points,
                                {**mapping, "history": "own_prices", "observation": "last close of the month",
                                 "income": "dividends are not included"})

    @cached_property
    def _listings(self) -> dict[str, Listing]:
        return _read_listings(self._data_dir / TICKER_FILE)

    def history_end(self) -> date:
        return self._industries.history_end()

    def monthly_return_dates(self, request: AssetRequest, end: date):
        if request.mode == "actual":
            levels = self._actual_levels(_ticker_key(request.identifier))
            return (day for day in levels if shift_month_end(day, -1) in levels)
        if request.mode != "industry_proxy":
            return None
        own = self.own_levels(request.identifier)
        if own is not None:
            return (day for day in own if day <= end and shift_month_end(day, -1) in own)
        mapping = self.resolve(request)
        return self._industries.monthly_return_dates(AssetRequest("FF49_INDUSTRY", mapping["industry"]), end)

    @lru_cache(maxsize=64)
    def _actual_levels(self, ticker):
        path = self._data_dir / "stock_total_returns" / f"{ticker}.csv"
        if not re.fullmatch(r"[A-Z0-9]+(?:-[A-Z0-9]+)*", ticker) or not path.is_file():
            raise HistoryUnavailable("actual_history_unavailable",
                                     f"Provide ticker-level total returns for {ticker} in data/equity/stock_total_returns.")
        levels = {}
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not {"date", "total_return_level"} <= set(reader.fieldnames or ()):
                raise HistoryUnavailable("invalid_source", f"{path.name} needs date and total_return_level columns.")
            for row in reader:
                try:
                    day = date.fromisoformat(row["date"])
                    level = float(row["total_return_level"])
                    if day != month_end(day) or day in levels or not isfinite(level) or level <= 0:
                        raise ValueError()
                except (ValueError, TypeError) as error:
                    raise HistoryUnavailable("invalid_source", f"{path.name} has an invalid observation on line {reader.line_num}.") from error
                levels[day] = level
        return levels

    def resolve(self, request: AssetRequest) -> dict[str, str]:
        ticker = _ticker_key(request.identifier)
        listing = self._listings.get(ticker)
        if listing is None:
            if not request.confirmed_us_common_stock:
                raise HistoryUnavailable(
                    "eligibility_unconfirmed",
                    f"{ticker!r} is absent from the ticker snapshot. Confirm the security type and choose an industry proxy.",
                )
            raise HistoryUnavailable(
                "unknown_ticker", f"{ticker!r} is absent from the ticker snapshot. Choose an industry proxy."
            )
        if listing.exchange.upper() not in EXCHANGES:
            exchange = listing.exchange or "exchange unavailable"
            raise HistoryUnavailable("unsupported_exchange", f"{ticker} has {exchange}; this provider supports NYSE and Nasdaq")
        if not listing.sic or int(listing.sic) < 100:
            raise HistoryUnavailable("missing_sic", f"{ticker} has no usable SIC in the snapshot")
        if listing.sic in NON_OPERATING_CODES or 6720 <= int(listing.sic) <= 6726:
            raise HistoryUnavailable(
                "unsupported_security", f"SEC SIC {listing.sic} for {ticker} is outside the common stock scope"
            )
        industry = self._industries.classify_sic(listing.sic)
        if industry is None and not listing.sic_description:
            raise HistoryUnavailable("unclassified_sic", f"{ticker} has unclassified SIC {listing.sic}")
        return {
            "ticker": listing.ticker,
            "issuer": listing.issuer,
            "cik": listing.cik,
            "exchange": listing.exchange,
            "sic": listing.sic,
            "sic_description": listing.sic_description,
            "industry": industry or "Other",
            "industry_mapping": "sic_range" if industry else "unmatched_operating_sic",
            "eligibility": "matched_listing_snapshot",
            "classification_source": f"Supplied {TICKER_FILE} snapshot and Siccodes49.txt",
        }

    def history(
        self, request: AssetRequest, start: date, end: date, frequency: str | None = None
    ) -> HistoricalSeries:
        if request.mode == "actual":
            ticker = _ticker_key(request.identifier)
            levels = self._actual_levels(ticker)
            mapping = self.resolve(request)
            if frequency not in (None, "monthly"):
                raise HistoryUnavailable("unsupported_frequency", "Ticker-level replay uses month-end observations.")
            first = month_end(start)
            last = month_end(end)
            if last > end:
                last = shift_month_end(last, -1)
            points = tuple((day, levels[day]) for day in sorted(levels) if first <= day <= last)
            if not points or (points[0][0], points[-1][0]) != (first, last):
                raise HistoryUnavailable("partial_coverage", f"{ticker} total-return levels do not cover {first} to {last}.")
            return HistoricalSeries(request, "monthly", "total_return",
                                    f"data/equity/stock_total_returns/{ticker}.csv", points, mapping)
        if request.mode != "industry_proxy":
            raise HistoryUnavailable("unsupported_mode", "Select industry_proxy for a historical stock proxy")

        own = self.own_levels(request.identifier)
        if own is not None:   # the stock itself, not its industry
            if frequency not in (None, "monthly"):
                raise HistoryUnavailable("unsupported_frequency", "Stock prices are replayed at month ends.")
            return self._own_history(request, own, start, end)
        mapping = self.resolve(request)
        industry_request = AssetRequest("FF49_INDUSTRY", mapping["industry"])
        series = self._industries.history(industry_request, start, end, frequency)
        return replace(series, request=request, mapping={**(series.mapping or {}), **mapping})


def build(data_dir: Path, dependencies: dict) -> ListedEquityProvider:
    return ListedEquityProvider(data_dir, dependencies["FF49_INDUSTRY"])
