"""Dow Jones Industrial Average price index: month-end closes in data/dow_jones_DJA_monthly.csv."""
import csv
from datetime import date
from pathlib import Path

from backtest.contracts import month_end

from .price_index import PriceIndex

FILE = "dow_jones_DJA_monthly.csv"


def build(data_dir: Path, dependencies: dict) -> PriceIndex:
    monthly: dict[date, float] = {}
    last_day = None
    with (data_dir / FILE).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            day = date.fromisoformat(row["last_trading_date"])
            key = month_end(day)
            if key in monthly:
                raise ValueError(f"Duplicate Dow Jones month {row['month']}")
            monthly[key] = float(row["close"])
            last_day = day
    if last_day is not None and (month_end(last_day) - last_day).days > 3:
        monthly.pop(month_end(last_day), None)  # the last month is still running
    return PriceIndex("Dow Jones Industrial Average price index", ("DJIA", "DJA", "DOW"), "data/" + FILE, monthly)
