"""Return, volatility and worst drawdown of one holding, from its saved prices or, failing that, its class.

Same formulas and the same window for every asset. Prices are price-only, so a holding's income yield is added
to the price return. Nothing here goes online: a stock is measured only if data/stocks/<TICKER>.csv exists, a coin
only if data/crypto/<SYMBOL>.csv exists (the holding's name is the ticker or symbol)."""
from __future__ import annotations

import csv
import math
from datetime import date, datetime
from pathlib import Path

import numpy as np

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


INDEX_ALIASES = {  # the tickers the form uses for the index classes (compare_intake names a holding by its ticker)
    "SP500": "SP500_INDEX", "SPX": "SP500_INDEX", "^GSPC": "SP500_INDEX", "S&P500": "SP500_INDEX", "S&P 500": "SP500_INDEX",
    "RUSSELL2000": "RUSSELL2000_INDEX", "RUT": "RUSSELL2000_INDEX", "^RUT": "RUSSELL2000_INDEX",
    "DJIA": "DJIA_INDEX", "DJI": "DJIA_INDEX", "^DJI": "DJIA_INDEX", "NASDAQ": "NASDAQ_INDEX", "^IXIC": "NASDAQ_INDEX",
}


def history_rows(name: str, asset_type: str) -> tuple[list[tuple[date, float]], str] | None:
    """(dated prices, where they came from), or None when the holding has no saved prices."""
    key = (name or "").strip().upper()
    key = INDEX_ALIASES.get(key, key)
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


def asset_risk(name: str, asset_type: str, assumed_return: float) -> dict:
    """{volatility, drawdown, price_return, source, months}. `assumed_return` is the class rate used when the
    history is missing or short (blended in proportion to how many months of history there are)."""
    cvol, cdd = CLASS_RISK[asset_type]
    found = history_rows(name, asset_type)
    series = monthly_prices(found[0]) if found else []
    if len(series) - 1 < C.MIN_MONTHS:
        why = "no saved prices" if not found else f"only {max(0, len(series) - 1)} months of prices"
        return {"volatility": cvol, "drawdown": cdd, "price_return": assumed_return, "months": 0,
                "source": f"assumed ({why}; class average)"}
    own = measure([p for _, p in series])
    w = min(1.0, own["months"] / C.FULL_MONTHS)
    blend = lambda a, b: w * a + (1 - w) * b  # noqa: E731
    tag = f"own history, {own['months']} months" + ("" if w >= 1 else f", blended {w:.0%} own / {1 - w:.0%} class")
    return {"volatility": blend(own["volatility"], cvol), "drawdown": blend(own["drawdown"], cdd),
            "price_return": blend(own["price_return"], assumed_return), "months": own["months"],
            "source": f"{tag} ({found[1]}, to {series[-1][0]})"}
