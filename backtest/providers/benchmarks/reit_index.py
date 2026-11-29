"""REITs: the FTSE Nareit All Equity REITs total return index, and how a REIT holding is routed.

A REIT holding (asset class REIT) is one of two things:

  a REIT fund (VNQ, VGSLX, FRXIX, ...)   its ticker is a registered fund share class, so it is replayed exactly like any
                                         mutual fund or ETF: on its own SEC-reported returns, its fees in the NAV
  a listed REIT (O, PLD, AMT, ...)       grows with the FTSE Nareit All Equity REITs index. The stock route would put
  or no ticker                           SIC 6798 in the Fama-French "Fin" industry, which is not real estate.

The index file is data/history/REAL_ESTATE.csv, the same file the projection reads (core/history): month-end levels of
the TOTAL return index (dividends reinvested), Dec 1971 onward; the source is recorded in data/history/assets.json.
"""
from __future__ import annotations

import csv
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from backtest.contracts import AssetRequest, HistoryUnavailable, month_end
from backtest.providers.annuities.price_index import PriceIndex

FILE = "history/REAL_ESTATE.csv"
IDENTIFIER = "NAREIT"
LABEL = "FTSE Nareit All Equity REITs total return index"


@lru_cache(maxsize=256)
def fund_kind(ticker: str | None) -> str | None:
    """ETF or MUTUAL_FUND when the ticker is a registered fund share class (a REIT fund), else None (a listed REIT,
    or the SEC fund archive is not installed)."""
    if not ticker or not ticker.strip():
        return None
    from backtest.registry import Registry  # imported here: the registry imports providers
    registry, today = Registry(), date.today()
    for kind in ("ETF", "MUTUAL_FUND"):
        try:
            registry.provider(kind).profile(AssetRequest(kind, ticker.strip().upper()), today)
            return kind
        except HistoryUnavailable as error:
            if error.code != "wrong_fund_type":  # not found, or no archive: not a fund we can replay
                return None
    return None


def build(data_dir: Path, dependencies: dict) -> PriceIndex:
    monthly: dict[date, float] = {}
    with (data_dir / FILE).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            day = month_end(datetime.strptime(row["Date"].strip(), "%m/%d/%Y").date())
            if day in monthly:
                raise ValueError(f"Duplicate REIT index month {day:%Y-%m}")
            monthly[day] = float(row["Price"].replace(",", ""))
    return PriceIndex(LABEL, (IDENTIFIER, "REIT"), "data/" + FILE + " (FTSE Nareit, reit.com)", monthly,
                      basis="total_return")
