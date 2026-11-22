"""Backtest a CI -> PI switch that involves the indexes annuities credit against: S&P 500, Dow Jones, Nasdaq
Composite and Russell 2000.

It works like backtest/mutual funds & ETF/backtest.py and backtest/TBills/Tbill_backtest.py and reuses the fund
script: the CI and PI come from a projection input or an intake form, the switch is made with the projection's own
day-1 code, and the same tables are printed (A: every year end, B: later switch years, C: every month end).
The difference is the index holdings. A holding whose ticker is SP500, DJIA, NASDAQ or RUSSELL2000 (an intake
form with asset class SP500_INDEX, DJIA_INDEX, NASDAQ_INDEX or RUSSELL2000_INDEX gets it automatically) grows with
that index's real monthly PRICE levels, through backtest/providers/annuities (the S&P 500 through
backtest/providers/benchmarks). Dividends are not in these files, so every index return is understated by its
yield. Mutual funds and ETFs with a ticker still use their SEC returns, T-bill holdings stay on the fund script's
scenario rate, and other holdings grow at the projection's scenario rate.

The annuity contract itself (cap, floor, participation rate) is not applied here: the holding grows with the full
index price return, less its expense ratio and advisory fee.

Run from the repository root:
    python backtest/Annuities/Annuity_backtest.py
    python backtest/Annuities/Annuity_backtest.py --input my_case.json --start 2010-12-31 --end 2025-12-31
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("fund_backtest", ROOT / "backtest" / "mutual funds & ETF" / "backtest.py")
fund = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fund)  # also puts the repo and projections/new on sys.path

from backtest.contracts import AssetRequest  # noqa: E402
from backtest.engine import INDEX_IDENTIFIERS  # noqa: E402
from backtest.registry import Registry  # noqa: E402

DEFAULT_INPUT = HERE / "annuity_case.json"
KIND_OF = {"SP500": "SP500_INDEX", "DJIA": "DJIA_INDEX", "NASDAQ": "NASDAQ_INDEX", "RUSSELL2000": "RUSSELL2000_INDEX"}
NAMES = {"SP500": "S&P 500", "DJIA": "Dow Jones", "NASDAQ": "Nasdaq Composite", "RUSSELL2000": "Russell 2000"}
REGISTRY = Registry()


def load(path: Path, overrides: dict, _fund_load=fund.load):
    """The fund script's loader, plus the index of every index holding in an intake form."""
    client, current, options, scenarios, tickers = _fund_load(path, overrides)
    import json
    data = json.loads(path.read_text(encoding="utf-8"))
    if "current_holdings" in data:
        for n, row in enumerate(data["current_holdings"], 1):
            name = INDEX_IDENTIFIERS.get(row.get("asset_class"))
            if name and not row.get("ticker"):
                tickers[row.get("holding_id") or f"h{n}"] = name
        for name, option in zip(options, data.get("proposed_options") or []):
            for n, row in enumerate(option.get("holdings") or [], 1):
                index = INDEX_IDENTIFIERS.get(row.get("asset_class"))
                if index and not row.get("ticker"):
                    tickers[f"{name[:12]}-new{n}"] = index
        for plan in options.values():  # a kept holding keeps its index
            for row in plan:
                if row.get("keep") and row["id"] not in overrides:
                    tickers[row["id"]] = tickers.get(row["keep"])
    tickers.update({k: v for k, v in overrides.items()})
    return client, current, options, scenarios, tickers


class IndexRates(fund.Rates):
    def index(self, p):
        ticker = (self.tickers.get(p.spec["id"]) or "").upper()
        return ticker if ticker in KIND_OF else None

    def source(self, p):
        name = self.index(p)
        return f"{NAMES[name]} price index" if name else super().source(p)

    def factors(self, p, start, end, frequency):
        name = self.index(p)
        if name is None:
            return super().factors(p, start, end, frequency)
        levels = dict(REGISTRY.history(AssetRequest(KIND_OF[name], name), start, end, "monthly").points)
        if frequency == "annual":
            levels = {d: v for d, v in levels.items() if (d.month, d.day) == (12, 31)}
        days = sorted(levels)
        fee = (p.spec["expense_ratio"] + p.spec["advisory_fee"]) / (1 if frequency == "annual" else 12)
        return {b: levels[b] / levels[a] * (1 - fee) for a, b in zip(days, days[1:])}


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    a, _ = ap.parse_known_args()
    if "--input" not in sys.argv:
        sys.argv[1:1] = ["--input", str(DEFAULT_INPUT)]
    fund.__doc__ = __doc__
    fund.Rates, fund.load = IndexRates, load
    fund.main()  # sections A, B and C, with the index holdings on their real price levels


if __name__ == "__main__":
    main()
