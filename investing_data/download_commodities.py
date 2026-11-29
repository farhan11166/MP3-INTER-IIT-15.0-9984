"""Download monthly commodity price benchmarks from the World Bank Pink Sheet."""

import argparse
import csv
from calendar import monthrange
from datetime import date
from io import BytesIO
from math import isfinite
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen
from urllib.error import URLError

from openpyxl import load_workbook


SOURCE = "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx"
OUTPUT = Path(__file__).resolve().parents[1] / "data/commodities/monthly_prices.csv"
SERIES = {
    "Gold": "GOLD", "Silver": "SILVER", "Platinum": "PLATINUM",
    "Crude oil, WTI": "WTI", "Crude oil, Brent": "BRENT", "Natural gas, US": "NATURAL_GAS_US",
    "Copper": "COPPER", "Aluminum": "ALUMINUM", "Nickel": "NICKEL", "Zinc": "ZINC",
    "Maize": "CORN", "Wheat, US HRW": "WHEAT_US_HRW", "Soybeans": "SOYBEANS",
    "Coffee, Arabica": "COFFEE_ARABICA", "Sugar, world": "SUGAR_WORLD",
    "Cocoa": "COCOA", "Cotton, A Index": "COTTON",
}


def prices(workbook):
    """Return reported prices with the observation month expressed as a month-end date."""
    sheet = workbook["Monthly Prices"]
    header, units = sheet.iter_rows(min_row=5, max_row=6, values_only=True)
    positions = {str(name).strip(): i for i, name in enumerate(header) if name}
    missing = SERIES.keys() - positions.keys()
    if missing:
        raise ValueError("Workbook is missing series: " + ", ".join(sorted(missing)))
    columns = {positions[name]: code for name, code in SERIES.items()}
    rows = []
    previous = date.min
    for row in sheet.iter_rows(min_row=7, values_only=True):
        match = re.fullmatch(r"(\d{4})M(\d{2})", str(row[0]).strip())
        if not match:
            continue
        year, month = map(int, match.groups())
        month_end = date(year, month, monthrange(year, month)[1])
        if month_end <= previous:
            raise ValueError(f"Duplicate or out-of-order month: {month_end}")
        previous = month_end
        for i, code in columns.items():
            value = row[i]
            if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
                rows.append((month_end, code, value, units[i].strip("()")))
    if {row[1] for row in rows} != set(SERIES.values()):
        raise ValueError("Workbook contains no usable prices for at least one selected series.")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, help="Use an existing Pink Sheet XLSX offline.")
    parser.add_argument("--output", type=Path, default=OUTPUT, help="Destination CSV.")
    args = parser.parse_args()
    if args.workbook:
        source = args.workbook
    else:
        request = Request(SOURCE, headers={"User-Agent": "MP3-Commodity-Data/1.0",
                                          "Accept": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"})
        try:
            with urlopen(request, timeout=30) as response:
                source = BytesIO(response.read())
        except URLError as error:
            parser.exit(1, f"Download failed: {error}. Download the Pink Sheet XLSX and pass --workbook.\n")
    workbook = load_workbook(source, read_only=True, data_only=True)
    try:
        rows = prices(workbook)
    finally:
        workbook.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=args.output.parent, delete=False) as output:
            temporary_path = Path(output.name)
            writer = csv.writer(output)
            writer.writerow(("Date", "Commodity", "Price", "Unit"))
            writer.writerows(rows)
        temporary_path.replace(args.output)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    print(f"Saved {len(rows):,} prices across {len(SERIES)} commodities to {args.output}")
    for code in SERIES.values():
        dates = [row[0] for row in rows if row[1] == code]
        print(f"  {code:17} {dates[0]} to {dates[-1]} ({len(dates)} months)")


if __name__ == "__main__":
    main()
