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

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # run as a script: make the repo's `backtest` package importable
    sys.path.insert(0, str(ROOT))

from backtest import switch  # noqa: E402  (the engine; the server's /api/switch_backtest uses it too)

DEFAULT_INPUT = Path(__file__).resolve().parent / "annuity_case.json"


def main():
    switch.cli(__doc__, "indexes", DEFAULT_INPUT)


if __name__ == "__main__":
    main()
