"""Russell 2000 (US small cap) price index: month closes in data/US Small Cap 2000 Historical Data.csv.

Each row is dated the first of its month and holds that month's closing level. A month that has not finished
(its last day is today or later) is dropped.
"""
import csv
from datetime import date, datetime
from pathlib import Path

from backtest.contracts import month_end

from .price_index import PriceIndex

FILE = "US Small Cap 2000 Historical Data.csv"


def build(data_dir: Path, dependencies: dict) -> PriceIndex:
    monthly: dict[date, float] = {}
    with (data_dir / FILE).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            key = month_end(datetime.strptime(row["Date"], "%m/%d/%Y").date())
            if key in monthly:
                raise ValueError(f"Duplicate Russell 2000 month ending {key}")
            monthly[key] = float(row["Price"].replace(",", ""))
    # the source's monthly file always ends with the month it was downloaded in, as of that day: not a month end.
    # Today's date cannot tell (the file may be older than the calendar), so the file's last month is never used.
    unfinished = [key for key in monthly if key >= date.today() or key == max(monthly)]
    for key in unfinished:
        monthly.pop(key)
    return PriceIndex("Russell 2000 price index", ("RUSSELL2000", "RUT", "R2000"), "data/" + FILE, monthly)
