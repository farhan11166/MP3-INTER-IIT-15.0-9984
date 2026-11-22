"""Nasdaq Composite price index: daily closes (FRED NASDAQXCMP) in data/NASDAQXCMP.csv."""
import csv
from datetime import date
from pathlib import Path

from .price_index import PriceIndex, monthly_from_daily

FILE = "NASDAQXCMP.csv"


def build(data_dir: Path, dependencies: dict) -> PriceIndex:
    daily: dict[date, float] = {}
    with (data_dir / FILE).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            text = (row.get("NASDAQXCMP") or "").strip()
            if not text or text == ".":  # FRED marks holidays and gaps with a dot or nothing
                continue
            day = date.fromisoformat(row["observation_date"])
            if day in daily:
                raise ValueError(f"Duplicate Nasdaq close for {day}")
            daily[day] = float(text)
    if len(daily) < 2:
        raise ValueError("The Nasdaq source must contain at least two closes")
    return PriceIndex("Nasdaq Composite price index", ("NASDAQ", "NASDAQXCMP", "IXIC"), "data/" + FILE,
                      monthly_from_daily(daily), daily)
