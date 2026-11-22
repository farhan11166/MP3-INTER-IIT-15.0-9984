"""Backtest a CI -> PI switch that involves Treasury bills, using the real 1-year T-bill yield (data/TBill.csv).

It works like backtest/mutual funds & ETF/backtest.py and reuses it: the CI and PI come from a projection input
or an intake form, the switch is made with the projection's own day-1 code, and the same tables are printed.
The difference is the T-bill holdings (asset_type TREASURY_BOND or MONEY_MARKET, intake TREASURY or MONEY_MARKET):
they grow with the historical 1-year Treasury yield (FRED DGS1), each year's yield compounded over its months,
through backtest/providers/rates/tbill.py. Mutual funds and ETFs with a ticker use their SEC returns; other
holdings grow at the projection's scenario rate.

At the end it also checks the T-bill projection model (core/tbill.py, AR(1) on yearly yields): fitted only on the
yields known at the switch date, how close was its path to the yields that followed, and how close was the fixed
rate projections/new gives each T-bill holding.

Run from the repository root:
    python backtest/TBills/Tbill_backtest.py
    python backtest/TBills/Tbill_backtest.py --input my_case.json --start 2005-12-31
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from datetime import date
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("fund_backtest", ROOT / "backtest" / "mutual funds & ETF" / "backtest.py")
fund = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fund)  # also puts the repo and projections/new on sys.path

from assets import Position, grow, scenario_rate  # noqa: E402
from backtest.contracts import AssetRequest  # noqa: E402
from backtest.providers.rates.tbill import TBillProvider  # noqa: E402
from core.tbill import model  # noqa: E402
from projection import build_portfolio  # noqa: E402

TBILL_CSV = ROOT / "data" / "TBill.csv"
TBILL_TYPES = {"TREASURY_BOND", "MONEY_MARKET"}
DEFAULT_INPUT = HERE / "tbill_case.json"
TBILLS = TBillProvider(TBILL_CSV)


class TBillRates(fund.Rates):
    def source(self, p):
        return "T-bill yield (DGS1)" if p.kind in TBILL_TYPES else super().source(p)

    def factors(self, p, start, end, frequency):
        if p.kind not in TBILL_TYPES:
            return super().factors(p, start, end, frequency)
        levels = dict(TBILLS.history(AssetRequest("TREASURY", "TBILL"), start, end).points)
        if frequency == "annual":
            levels = {d: v for d, v in levels.items() if (d.month, d.day) == (12, 31)}
        days = sorted(levels)
        fee = (p.spec["expense_ratio"] + p.spec["advisory_fee"]) / (1 if frequency == "annual" else 12)
        return {b: levels[b] / levels[a] * (1 - fee) for a, b in zip(days, days[1:])}


def after_tax(p, value, income_tax, gain_tax, _fund_rule=fund.after_tax):
    """T-bill interest is ordinary income (federal), not a capital gain."""
    if p.kind in TBILL_TYPES and p.pool == "TAXABLE":
        return value - max(0.0, value - p.basis) * income_tax
    return _fund_rule(p, value, income_tax, gain_tax)


def model_check(a):
    """The T-bill projection model, fitted on yields known at the switch date, against what followed."""
    years, rates, *_ = model(TBILL_CSV)
    known = np.array([r for y, r in zip(years, rates) if y <= a.start.year])
    actual = {y: float(r) for y, r in zip(years, rates) if a.start.year < y <= a.end.year}
    phi, c = np.polyfit(known[:-1], known[1:], 1)
    phi = min(phi, 0.999)
    mu = c / (1 - phi)
    path, r = [], float(known[-1])  # as in core/tbill.py: the first year earns the latest known yield
    for _ in actual:
        path.append(r)
        r = mu + phi * (r - mu)
    client, current, _, scenarios, _ = fund.load(a.input, {})
    scenario = next((s for s in scenarios if s.get("name") == a.scenario), scenarios[0])
    ci, _ = build_portfolio(current, None, int(client["current_age"]), gross=False)
    fixed = {}
    for p in ci:
        if p.kind in TBILL_TYPES:
            unit = Position(dict(p.spec), 1.0, 1.0)
            grow(unit, scenario_rate(p.spec, scenario), gross=False)
            fixed[p.spec["id"]] = unit.value - 1

    print(f"\nD. T-bill projection model check: fitted on {years[0]}-{a.start.year} "
          f"(long-run mean {mu:.2%}, persistence {phi:.2f}), then compared with the yields that followed")
    head = "".join(f"{'fixed ' + k:>12}" for k in fixed)
    print(f"  {'year':<6}{'actual':>9}{'AR(1) model':>13}{head}")
    for (y, act), m in zip(actual.items(), path):
        print(f"  {y:<6}{act:>9.2%}{m:>13.2%}" + "".join(f"{v:>12.2%}" for v in fixed.values()))
    n = len(actual)
    growth = lambda rs: float(np.prod([1 + x for x in rs]))  # noqa: E731
    cols = [("actual", list(actual.values())), ("AR(1) model", path)]
    cols += [(f"fixed {k} ({scenario.get('name')})", [v] * n) for k, v in fixed.items()]
    for name, rs in cols:
        g = growth(rs)
        print(f"  {name:<24} $1 -> ${g:.3f}  ({g ** (1 / n) - 1:.2%} a year)")
    err = np.array(path) - np.array(list(actual.values()))
    print(f"  AR(1) model error: mean {err.mean():+.2%}, mean absolute {np.abs(err).mean():.2%} a year")


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    ap.add_argument("--scenario", default="Base")
    ap.add_argument("--start", type=date.fromisoformat, default=date(2015, 12, 31))
    ap.add_argument("--end", type=date.fromisoformat, default=date(2025, 12, 31))
    a, _ = ap.parse_known_args()
    if "--input" not in sys.argv:
        sys.argv[1:1] = ["--input", str(DEFAULT_INPUT)]
    fund.__doc__ = __doc__
    fund.Rates, fund.after_tax = TBillRates, after_tax
    fund.main()  # sections A, B and C, with T-bill holdings on their real yields
    model_check(a)


if __name__ == "__main__":
    main()
