"""Map listed US common shares to a French industry portfolio."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property
from pathlib import Path
from typing import Protocol

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, Provider

TICKER_FILE = "cik_ticker_sic.csv"
TICKER_FIELDS = ("cik", "name", "ticker", "exchange", "sic", "sicDescription")
EXCHANGES = {"NYSE", "NASDAQ"}
# SEC identifiers for special entities and products outside the operating stock universe.
NON_OPERATING_CODES = {"6189", "6770", "8880", "8888", "9721", "9995", "9999"}


class IndustryLookup(Provider, Protocol):
    def classify_sic(self, sic: str) -> str | None: ...
    def history_end(self) -> date: ...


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
        self._industries = industries

    @cached_property
    def _listings(self) -> dict[str, Listing]:
        return _read_listings(self._data_dir / TICKER_FILE)

    def history_end(self) -> date:
        return self._industries.history_end()

    def resolve(self, request: AssetRequest) -> dict[str, str]:
        ticker = _ticker_key(request.identifier)
        listing = self._listings.get(ticker)
        if listing is None:
            raise HistoryUnavailable("unknown_ticker", f"{ticker!r} is absent from the ticker snapshot")
        if listing.exchange.upper() not in EXCHANGES:
            exchange = listing.exchange or "exchange unavailable"
            raise HistoryUnavailable("unsupported_exchange", f"{ticker} has {exchange}; this provider supports NYSE and Nasdaq")
        if not listing.sic or int(listing.sic) < 100:
            raise HistoryUnavailable("missing_sic", f"{ticker} has no usable SIC in the snapshot")
        if listing.sic in NON_OPERATING_CODES or 6720 <= int(listing.sic) <= 6726:
            raise HistoryUnavailable(
                "unsupported_security", f"SEC SIC {listing.sic} for {ticker} is outside the common stock scope"
            )
        if not request.confirmed_us_common_stock:
            raise HistoryUnavailable(
                "eligibility_unconfirmed",
                f"Confirm {ticker} is a US common stock; {TICKER_FILE} lacks security type and issuer domicile",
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
            "eligibility": "user_confirmed_us_common_stock",
            "classification_source": f"Supplied {TICKER_FILE} snapshot and Siccodes49.txt",
        }

    def history(
        self, request: AssetRequest, start: date, end: date, frequency: str | None = None
    ) -> HistoricalSeries:
        if request.mode == "actual":
            raise HistoryUnavailable(
                "actual_history_unavailable", "Provide ticker-level total returns or prices with splits and dividends"
            )
        if request.mode != "industry_proxy":
            raise HistoryUnavailable("unsupported_mode", "Select industry_proxy for a historical stock proxy")

        mapping = self.resolve(request)
        industry_request = AssetRequest("FF49_INDUSTRY", mapping["industry"])
        series = self._industries.history(industry_request, start, end, frequency)
        return replace(series, request=request, mapping={**(series.mapping or {}), **mapping})


def build(data_dir: Path, dependencies: dict) -> ListedEquityProvider:
    return ListedEquityProvider(data_dir, dependencies["FF49_INDUSTRY"])
