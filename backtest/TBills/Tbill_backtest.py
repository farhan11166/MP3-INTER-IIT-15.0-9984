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

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # run as a script: make the repo's `backtest` package importable
    sys.path.insert(0, str(ROOT))

from backtest import switch  # noqa: E402  (the engine; the server's /api/switch_backtest uses it too)

DEFAULT_INPUT = Path(__file__).resolve().parent / "tbill_case.json"


def main():
    switch.cli(__doc__, "tbills", DEFAULT_INPUT)


if __name__ == "__main__":
    main()
