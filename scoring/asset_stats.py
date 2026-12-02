"""Return and risk from local prices, observed backtest histories, or class assumptions."""
from __future__ import annotations

import csv
import math
import re
from datetime import date, datetime
from pathlib import Path

import numpy as np

from backtest.contracts import AssetRequest, HistoryUnavailable
from backtest.sources.french import shift_month_end
from . import config as C

DATA = Path(__file__).resolve().parents[1] / "data"
INDEX_FILES = {  # holding name -> (file, date column, price column, date format)
    "SP500_INDEX": ("S&P_500_Historical_Data.csv", "Date", "Price", "%m/%d/%Y"),
    "RUSSELL2000_INDEX": ("US Small Cap 2000 Historical Data.csv", "Date", "Price", "%m/%d/%Y"),
    "DJIA_INDEX": ("dow_jones_DJA_monthly.csv", "last_trading_date", "close", "%Y-%m-%d"),
    "NASDAQ_INDEX": ("NASDAQXCMP.csv", "observation_date", "NASDAQXCMP", "%Y-%m-%d"),
}
# (yearly volatility, worst drawdown) when a holding has no price file. Assumptions, labelled as such.
CLASS_RISK = {
    "STOCK": (0.28, 0.55), "MUTUAL_FUND": (0.16, 0.50), "ETF": (0.16, 0.50), "VARIABLE_ANNUITY": (0.14, 0.45),
    "CHECKING": (0.0, 0.0), "SAVINGS": (0.0, 0.0), "MONEY_MARKET": (0.005, 0.0), "CD": (0.0, 0.0),
    "TREASURY_BOND": (0.06, 0.15), "CORPORATE_BOND": (0.07, 0.20), "MUNICIPAL_BOND": (0.05, 0.12),
    "BOND_FUND": (0.05, 0.15), "FIXED_ANNUITY": (0.0, 0.0), "INCOME_ANNUITY": (0.0, 0.0),
    "WHOLE_LIFE": (0.0, 0.0), "TERM_LIFE": (0.0, 0.0), "REAL_ESTATE": (0.17, 0.40), "GOLD": (0.15, 0.45),
    "CRYPTO": (0.60, 0.80), "OTHER": (0.20, 0.50),
}


def _number(text: str) -> float | None:
    try:
        return float(str(text).replace(",", "").strip())
    except ValueError:
        return None


def _read(path: Path, dcol: str, pcol: str, fmt: str) -> list[tuple[date, float]]:
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            price = _number(r.get(pcol, ""))
            try:
                day = datetime.strptime(r[dcol].strip(), fmt).date()
            except (KeyError, ValueError):
                continue
            if price is not None and price > 0:
                rows.append((day, price))
    return sorted(rows)


def monthly_prices(rows: list[tuple[date, float]]) -> list[tuple[date, float]]:
    """The last price of each calendar month inside the measuring window, oldest first."""
    if not rows:
        return []
    last = rows[-1][0]
    start = date(last.year - C.WINDOW_YEARS, last.month, 1)
    by_month: dict[tuple[int, int], tuple[date, float]] = {}
    for day, price in rows:
        if day >= start:
            by_month[(day.year, day.month)] = (day, price)
    return [by_month[k] for k in sorted(by_month)]


def history_rows(name: str, asset_type: str) -> tuple[list[tuple[date, float]], str] | None:
    """(dated prices, where they came from), or None when the holding has no saved prices."""
    key = (name or "").strip().upper()
    if key in INDEX_FILES:
        file, dcol, pcol, fmt = INDEX_FILES[key]
        path = DATA / file
        return (_read(path, dcol, pcol, fmt), file) if path.is_file() else None
    folder = {"STOCK": "stocks", "ETF": "stocks", "CRYPTO": "crypto"}.get(asset_type)
    if folder and key and all(c.isalnum() or c in "-." for c in key):
        path = DATA / folder / f"{key.replace('.', '-')}.csv"
        if path.is_file():
            return _read(path, "Date", "Close", "%Y-%m-%d"), f"data/{folder}/{path.name}"
    return None


def measure(prices: list[float]) -> dict:
    """Volatility, worst drawdown and price CAGR from month-end prices (oldest first)."""
    m = np.asarray(prices, dtype=float)
    r = np.diff(np.log(m))
    months = len(r)
    return {"months": months, "volatility": float(r.std(ddof=1) * math.sqrt(12)),
            "drawdown": float(-(m / np.maximum.accumulate(m) - 1).min()),
            "price_return": float((m[-1] / m[0]) ** (12 / months) - 1)}


def asset_risk(name: str, asset_type: str, assumed_return: float, *, market=None) -> dict:
    """{volatility, drawdown, price_return, source, months}. `assumed_return` is the class rate used when the
    history is missing or short (blended in proportion to how many months of history there are)."""
    cvol, cdd = CLASS_RISK[asset_type]
    found = history_rows(name, asset_type)
    total_return = False
    unavailable = None
    identifier = name.strip().upper()
    if (not found and market is not None and asset_type in {"STOCK", "MUTUAL_FUND", "ETF"}
            and re.fullmatch(r"[A-Z][A-Z0-9./-]{0,11}", identifier)
            and identifier not in {"STOCK", "MUTUAL_FUND", "ETF"}):
        try:
            if asset_type == "STOCK":
                request = AssetRequest("LISTED_EQUITY", identifier, "actual")
                dates = set(market.monthly_return_dates(request, date.today()))
                if not dates:
                    raise ValueError("no consecutive monthly stock returns")
                end = max(dates)
                start = end
                for _ in range(C.FULL_MONTHS):
                    if start not in dates:
                        break
                    start = shift_month_end(start, -1)
                observed = market.history(request, start, end, "monthly")
            else:
                observed = market.longest_history(AssetRequest(asset_type, identifier), "monthly")
            found = (observed.points, observed.source)
            total_return = observed.return_basis == "total_return"
        except (OSError, ValueError) as error:
            unavailable = str(error)
    series = monthly_prices(found[0]) if found else []
    if series:
        start = 0
        for i, ((before, _), (after, _)) in enumerate(zip(series, series[1:]), 1):
            if (after.year - before.year) * 12 + after.month - before.month != 1:
                start = i
        series = series[start:]
    if len(series) - 1 < C.MIN_MONTHS:
        why = (unavailable or "no saved prices") if not found else f"only {max(0, len(series) - 1)} continuous months"
        return {"volatility": cvol, "drawdown": cdd, "price_return": assumed_return, "months": 0,
                "total_return_weight": 0.0, "embedded_expense_weight": 0.0,
                "source": f"assumed ({why}; class average)"}
    own = measure([p for _, p in series])
    w = min(1.0, own["months"] / C.FULL_MONTHS)
    blend = lambda a, b: w * a + (1 - w) * b  # noqa: E731
    tag = f"own history, {own['months']} months" + ("" if w >= 1 else f", blended {w:.0%} own / {1 - w:.0%} class")
    return {"volatility": blend(own["volatility"], cvol), "drawdown": blend(own["drawdown"], cdd),
            "price_return": blend(own["price_return"], assumed_return), "months": own["months"],
            "total_return_weight": w if total_return else 0.0,
            "embedded_expense_weight": w if total_return and asset_type in {"MUTUAL_FUND", "ETF"} else 0.0,
            "source": f"{tag} ({found[1]}, {'total' if total_return else 'price'} return, "
                      f"{series[0][0]} to {series[-1][0]})"}
