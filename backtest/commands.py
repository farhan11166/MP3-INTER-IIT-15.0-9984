"""Command-line entry points for historical replay and equity models."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Sequence

from .registry import Registry
from .workflow import asset_from_data, historical_replay


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("history", "model", "forecast"):
        command = commands.add_parser(name)
        command.add_argument("kind", help="Registered provider, e.g. MUTUAL_FUND, ETF, FF49_INDUSTRY or SP500_INDEX")
        command.add_argument("identifier", help="Fund ticker or SEC Class ID, stock ticker, industry code or SP500")
        command.add_argument("--mode", default="observed")
        command.add_argument("--confirm-us-common-stock", dest="confirmed_us_common_stock", action="store_true")
        command.add_argument("--config", type=Path)
        command.add_argument("--data-dir", type=Path)
        command.add_argument("--output", type=Path, help="Write all results and dated observations as JSON")
        if name != "model":
            command.add_argument("--amount", type=float, default=10_000)
        if name == "history":
            command.add_argument("--start", type=date.fromisoformat)
            command.add_argument("--end", type=date.fromisoformat)
            command.add_argument("--longest", action="store_true", help="Use the longest uninterrupted reported fund history")
            command.add_argument("--frequency", choices=("daily", "monthly", "annual"))
            command.add_argument("--compare-sp500", action="store_true")
        else:
            command.add_argument("--as-of")
            command.add_argument("--minimum-months", type=int, default=120)
            command.add_argument("--availability-lag-months", type=int, default=1)
        if name == "model":
            command.add_argument("--evaluation-start")
        if name == "forecast":
            command.add_argument("--years", type=int, default=5)
            command.add_argument("--paths", type=int, default=250)
            command.add_argument("--seed", type=int, default=7)
            command.add_argument("--benchmark-annual-return", type=float)
            command.add_argument("--benchmark-basis", choices=("price_return", "total_return"))
            command.add_argument("--taper-months", type=int)
            command.add_argument("--concentration-annual-volatility", type=float, default=0.0)
            command.add_argument("--current-age", type=int, help="Also show ages 70, 80 and 90 within the horizon")
            command.add_argument("--comparison-json", type=Path, help="Asset JSON object for a shared-scenario comparison")
            command.add_argument("--comparison-concentration-annual-volatility", type=float, default=0.0)
    options = parser.parse_args(argv)
    if options.command == "history":
        if options.longest and (options.start is not None or options.end is not None):
            parser.error("--longest determines the date range. Omit --start and --end.")
        if not options.longest and (options.start is None or options.end is None):
            parser.error("Supply --start and --end, or use --longest for reported fund returns.")
    try:
        market = Registry(options.config, options.data_dir)
        asset = {key: getattr(options, key) for key in ("kind", "identifier", "mode", "confirmed_us_common_stock")}
        if options.command == "history":
            comparison = asset_from_data({"kind": "SP500_INDEX", "identifier": "SP500"}) if options.compare_sp500 else None
            result = historical_replay(market, asset_from_data(asset), options.start, options.end,
                                       options.amount, options.frequency, comparison)
        else:
            from .equity_workflow import equity_forecast, model_report
            action = model_report if options.command == "model" else equity_forecast
            data = {**vars(options), "asset": asset}
            if options.command == "forecast" and options.comparison_json:
                data["comparison"] = json.loads(options.comparison_json.read_text(encoding="utf-8-sig"))
            result = action(data, market)
        if options.output:
            options.output.parent.mkdir(parents=True, exist_ok=True)
            options.output.write_text(json.dumps(result, indent=2, allow_nan=False, default=date.isoformat) + "\n",
                                      encoding="utf-8")
        _print_result(result, options.command)
        if options.output:
            print(f"Full results: {options.output.resolve()}")
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(f"{options.command.capitalize()} failed: {error}", file=sys.stderr)
        return 1
    return 0 if result["status"] == "ok" else 2


def _print_result(result: dict, command: str) -> None:
    if command == "history":
        for row in result["results"]:
            symbol = row["asset"]["identifier"]
            if row["status"] == "ok":
                basis = row["return_basis"].replace("_", " ")
                print(f"{symbol}: ${row['metrics']['ending_value']:,.2f}, "
                      f"{row['metrics']['total_return']:+.4%} ({basis}, {row['frequency']}; {row['start']} to {row['end']})")
            else:
                print(f"{symbol}: {row['message']}")
            if row.get("mapping", {}) and "proxy_months" in row["mapping"]:
                print(f"  {row['mapping']['observed_months']} observed months, {row['mapping']['proxy_months']} modeled months")
        for note in result["notes"]:
            print(note)
    elif result["status"] != "ok":
        print(result["message"])
    elif command == "model":
        fit, evaluation = result["fit"], result["evaluation"]
        print(f"Fit: {fit['observations']} monthly observations, R-squared {fit['r_squared']:.4f}")
        print(f"Walk-forward: {evaluation['observations']} months, "
              f"MAE {evaluation['mean_absolute_error']:.2%}, RMSE {evaluation['root_mean_squared_error']:.2%}")
    else:
        end = result["path"][-1]
        print(f"Scenario ending wealth on {end['month']}: "
              f"10th ${end['p10']:,.2f}, median ${end['p50']:,.2f}, 90th ${end['p90']:,.2f}")
        for age, row in result["wealth_at_ages"].items():
            print(f"Age {age}: median ${row['p50']:,.2f}")
        if "comparison" in result:
            other = result["comparison"]
            print(f"{other['asset']['identifier']} comparison median ending wealth: ${other['path'][-1]['p50']:,.2f}")
