"""Compare the project backtest with published fund and stock checkpoints."""

import argparse
import csv
from datetime import date, datetime
from io import BytesIO
from math import isclose, prod
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PRINCIPAL = 10_000.0
APPLE_SOURCE = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm"


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def simulate(market, asset_class, ticker, start, end, holding_type, sleeve_type, run):
    holding = holding_type(asset_class, PRINCIPAL, ticker=ticker,
                           expense_in_price=True, contract_fee=0)
    prices = market.series(asset_class, start, end, ticker=ticker)
    if prices.source != f"cache:{ticker}":
        raise ValueError(f"Expected {ticker} cache, got {prices.source}")
    test = run([sleeve_type("audit", holding, holding)], market, start, end,
               current_age=40, retirement_age=65)
    path = dict(zip(test.dates, test.portfolios["CI"].values, strict=True))
    return path, prices.prices


def read_vti_reference():
    closes = {}
    for line in (HERE / "vti_issuer_close.tsv").read_text().splitlines():
        label, price = line.split("\t")
        day = datetime.strptime(label, "%a %B %d, %I:%M:%S %p %Y").date()
        closes[day] = float(price.replace("$", "").replace(",", ""))
    dividends = {}
    for line in (HERE / "vti_issuer_distributions.tsv").read_text().splitlines():
        _, amount, _, _, ex_date = line.split("\t")
        day = datetime.strptime(ex_date, "%m/%d/%Y").date()
        dividends[day] = dividends.get(day, 0.0) + float(amount.strip("$"))
    return closes, dividends


def vti_daily(run_asset, output):
    closes, dividends = read_vti_reference()
    start, end = min(closes), max(closes)
    path, cached = run_asset("EQUITY_ETF", "VTI", start, end)
    if closes.keys() != path.keys():
        raise ValueError(f"VTI dates differ: issuer only {closes.keys() - path.keys()}, "
                         f"engine only {path.keys() - closes.keys()}")
    rows = []
    share_value = adjusted_value = PRINCIPAL
    previous = start
    for day in sorted(closes):
        dividend = dividends.get(day, 0.0)
        if day != start:
            # These two conventions differ only on ex-dividend dates.
            share_value *= (closes[day] + dividend) / closes[previous]
            adjusted_value *= closes[day] / (closes[previous] - dividend)
        rows.append(dict(
            date=day, issuer_close=closes[day], dividend=dividend, cached_adjusted_close=cached[day],
            engine_value=path[day], issuer_ex_close_reinvest_value=share_value,
            issuer_prior_close_adjustment_value=adjusted_value,
            gap_ex_close_bps=(path[day] / share_value - 1) * 10_000,
            gap_prior_close_bps=(path[day] / adjusted_value - 1) * 10_000,
            engine_daily_return=path[day] / path[previous] - 1,
            issuer_daily_ex_close_return=(closes[day] + dividend) / closes[previous] - 1,
        ))
        previous = day
    write_csv(output / "vti_daily_comparison.csv", rows)


def vanguard_mutual_daily(run_asset, output, ticker, nav_file, distribution_file):
    closes = {}
    for line in nav_file.read_text().splitlines():
        columns = line.split("\t")
        if len(columns) == 2 and columns[1].startswith("$"):
            day = date.fromisoformat(columns[0])
            if date(2025, 5, 16) <= day <= date(2025, 12, 31):
                closes[day] = float(columns[1].strip("$"))
    distributions = {}
    for line in distribution_file.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) != 6 or parts[0] not in {
            "Income", "Short-term Capital Gain", "Long-term Capital Gain",
        }:
            continue
        day = datetime.strptime(parts[4], "%m/%d/%Y").date()
        distributions.setdefault(day, []).append((float(parts[1].strip("$")), float(parts[5].strip("$"))))
    start, end = min(closes), max(closes)
    path, cached = run_asset("EQUITY_MUTUAL_FUND", ticker, start, end)
    if closes.keys() != path.keys():
        raise ValueError(f"{ticker} dates differ: issuer only {closes.keys() - path.keys()}, "
                         f"engine only {path.keys() - closes.keys()}")
    shares = PRINCIPAL / closes[start]
    adjusted_value = PRINCIPAL
    previous = start
    rows = []
    for day in sorted(closes):
        payments = distributions.get(day, [])
        total = sum(amount for amount, _ in payments)
        if day != start:
            shares *= 1 + sum(amount / price for amount, price in payments)
            adjusted_value *= closes[day] / (closes[previous] - total)
        reference = shares * closes[day]
        rows.append(dict(
            date=day, issuer_nav=closes[day], distribution=total, cached_adjusted_close=cached[day],
            engine_value=path[day], issuer_reinvest_value=reference,
            issuer_prior_close_adjustment_value=adjusted_value,
            gap_issuer_reinvest_bps=(path[day] / reference - 1) * 10_000,
            gap_prior_close_bps=(path[day] / adjusted_value - 1) * 10_000,
            engine_daily_return=path[day] / path[previous] - 1,
        ))
        previous = day
    write_csv(output / f"{ticker.lower()}_daily_comparison.csv", rows)


def run_audit(engine_root, output, cache_dir):
    sys.path.insert(0, str(engine_root))
    from backtest.engine import Holding, Sleeve, run_backtest
    from backtest.market_data import MarketData, load_local_sp500_csv

    market = MarketData(cache_dir=cache_dir, offline=True)
    def run_asset(asset_class, ticker, start, end):
        return simulate(market, asset_class, ticker, start, end, Holding, Sleeve, run_backtest)

    # The local index calendar is a cross-check for missing fund dates. Its 2025
    # closes were independently reconciled against the FRED SP500 series.
    calendar = load_local_sp500_csv(ROOT / "data" / "S&P_500_Historical_Data.csv")
    with (HERE / "fund_references.csv").open(encoding="utf-8", newline="") as stream:
        references = list(csv.DictReader(stream))
    apple_start, apple_end = date(2020, 9, 25), date(2025, 9, 26)
    apple_path, _ = run_asset("INDIVIDUAL_STOCK", "AAPL", apple_start, apple_end)
    apple_value = apple_path[apple_end] / PRINCIPAL * 100
    write_csv(output / "apple_checkpoint.csv", [dict(
        ticker="AAPL", start=apple_start, end=apple_end, engine_ending_per_100=apple_value,
        reported_ending_per_100=234, observations=len(apple_path),
        match_to_reported_dollar=round(apple_value) == 234, source_url=APPLE_SOURCE,
    )])
    annual_rows = []
    for row in references:
        year = int(row["year"])
        start = max(day for day in calendar if day.year == year - 1)
        end = max(day for day in calendar if day.year == year)
        expected_dates = {day for day in calendar if start <= day <= end}
        path, prices = run_asset(row["asset_class"], row["ticker"], start, end)
        cached = {day: PRINCIPAL * (price / prices[start]) for day, price in prices.items()}
        internal_error = max(abs(value - cached[day]) for day, value in path.items())
        if not isclose(internal_error, 0, abs_tol=1e-8):
            raise ValueError(f"Engine output does not reproduce {row['ticker']} cached series")
        result_pct = (path[end] / PRINCIPAL - 1) * 100
        gap_bps = (result_pct - float(row["return_pct"])) * 100
        annual_rows.append(dict(
            ticker=row["ticker"], year=year, start=start, end=end, observations=len(path),
            missing_dates=len(expected_dates - path.keys()), extra_dates=len(path.keys() - expected_dates),
            engine_return_pct=result_pct, issuer_return_pct=row["return_pct"],
            gap_bps=gap_bps, rounding_match=abs(gap_bps) <= 0.5,
            internal_max_gap_dollars=internal_error, issuer_basis=row["basis"],
            source_url=row["source_url"],
        ))
    write_csv(output / "fund_checkpoints.csv", annual_rows)
    vti_daily(run_asset, output)
    vanguard_mutual_daily(run_asset, output, "VDIGX",
                          HERE / "vdigx_issuer_nav.tsv", HERE / "vdigx_issuer_distributions.tsv")
    vanguard_mutual_daily(run_asset, output, "VFIAX",
                          HERE / "vfiax_issuer_nav.tsv", HERE / "vfiax_issuer_distributions.tsv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-ref", default="2ade7770a71576b847e36ac56fcc6bbc27d24b66",
                        help="Local Git ref to audit. Defaults to the original audit revision.")
    parser.add_argument("--cache-dir", type=Path, help="Optional override for the cache from the selected revision")
    parser.add_argument("--output", type=Path, default=HERE / "results")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    ref = subprocess.check_output(
        ["git", "rev-parse", "--verify", f"{args.engine_ref}^{{commit}}"], cwd=ROOT, text=True,
    ).strip()
    code = subprocess.check_output(
        ["git", "archive", "--format=zip", ref, "backtest", "core"], cwd=ROOT,
    )
    with TemporaryDirectory(prefix="mp3_asset_audit_") as temp:
        with ZipFile(BytesIO(code)) as archive:
            for entry in archive.namelist():
                if entry.endswith(".py") or (entry.startswith("backtest/market_cache/") and entry.endswith(".json")):
                    archive.extract(entry, temp)
        cache = args.cache_dir.resolve() if args.cache_dir else Path(temp) / "backtest" / "market_cache"
        run_audit(Path(temp), args.output, cache)
    (args.output / "engine_revision.txt").write_text(ref + "\n", encoding="utf-8")
    print(f"Audited {ref[:7]}. Evidence written to {args.output}")


if __name__ == "__main__":
    main()
