"""Shared inflation assumption and observed monthly US CPI."""

import csv
from datetime import date
from functools import lru_cache
from math import isfinite
from pathlib import Path

from backtest.contracts import month_end

DEFAULT_INFLATION = 0.025
CPI_FILE = "shiller-monthly.csv"


@lru_cache(maxsize=4)
def load_monthly_cpi(path: Path) -> dict[date, float]:
    """Read the CPI snapshot, using calendar month-end keys."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not {"year", "month", "cpi"} <= set(reader.fieldnames or ()):
                raise ValueError(f"{path.name} needs year, month and cpi columns")
            levels = {}
            for row in reader:
                key = month_end(date(int(row["year"]), int(row["month"]), 1))
                if not (row["cpi"] or "").strip():
                    continue
                value = float(row["cpi"])
                if key in levels or not isfinite(value) or value <= 0:
                    raise ValueError(f"{path.name} has an invalid or duplicate CPI level for {key:%Y-%m}")
                levels[key] = value
            return levels
    except FileNotFoundError:
        return {}
