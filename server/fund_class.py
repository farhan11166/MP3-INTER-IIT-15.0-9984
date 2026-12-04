"""What a fund entered as "ETF" or "Mutual fund" holds, so the projections treat a bond fund as bonds, a money market
fund as cash and a gold trust as gold instead of as a stock fund. The answer comes from the SEC fund archive
(backtest/providers/funds: FundProvider.held_class). A fund the archive cannot class keeps the form's own class."""
from __future__ import annotations

from datetime import date
from functools import lru_cache

FUND_CLASSES = ("ETF", "MUTUAL_FUND")   # the form's two fund classes that say nothing about what the fund holds
# what a fund holds -> the form class it is projected as (both projections know these three)
HELD_AS = {"BOND": "BOND_FUND", "CASH": "MONEY_MARKET", "GOLD": "GOLD_COMMODITIES", "SILVER": "GOLD_COMMODITIES",
           "PLATINUM": "GOLD_COMMODITIES"}
LABELS = {"BOND": "a bond fund", "CASH": "a money market fund", "GOLD": "gold", "SILVER": "silver", "PLATINUM": "platinum"}


@lru_cache(maxsize=None)
def _provider():
    from backtest.registry import Registry
    return Registry().provider("ETF")


@lru_cache(maxsize=1024)
def _held(ticker: str, day: date) -> dict | None:
    from backtest.contracts import HistoryUnavailable
    try:
        return _provider().held_class(ticker, day)
    except (HistoryUnavailable, OSError, ValueError):   # no archive installed: nothing is reclassed
        return None


def held_class(row: dict) -> dict | None:
    """{class, shares, basis, label} when the row is a fund by ticker that holds something other than stocks; None for
    a stock fund, a row that is not an ETF or mutual fund, a row with no ticker, or a fund the archive cannot class."""
    ticker = str(row.get("ticker") or "").strip().upper()
    if str(row.get("asset_class") or row.get("asset_type") or "").upper() not in FUND_CLASSES or not ticker:
        return None
    held = _held(ticker, date.today())
    if not held or held["class"] not in LABELS:
        return None
    return {**held, "ticker": ticker, "label": LABELS[held["class"]]}


def note(tickers: dict[str, str]) -> str | None:
    """One sentence for the results: which funds are projected as something other than a stock fund. {ticker: label}."""
    if not tickers:
        return None
    parts = [f"{ticker} as {label}" for ticker, label in sorted(tickers.items())]
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return (f"Funds are projected by what they hold, not by the ETF or mutual fund label: {listed}. What a fund holds "
            "comes from its latest SEC holdings report (a metal trust: its prospectus). The history backtest uses each "
            "fund's own returns either way.")
