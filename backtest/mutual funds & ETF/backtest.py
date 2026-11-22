"""Backtest a CI -> PI switch on the SEC mutual fund / ETF archive.

The CI and PI come from the same JSON the projection uses (default: projections/new/sample_input.json), or from
the intake form the app posts (current_holdings / proposed_options). The switch is made with the projection's
own day-1 code (build_portfolio and run in projections/new/projection.py), so exit fees, surrender charges,
purchase fees and day-1 taxes match the projection. Day-1 tax is paid from the portfolio, taxable money first.

After the switch, mutual fund and ETF holdings grow with the fund's real reported total returns:
  * every year end from SEC prospectus calendar-year returns (mfrr), 10 years by default;
  * every month end from SEC Form N-PORT share-class returns (late 2019 onward).
Other holdings (annuities, real estate, crypto, bonds, gold, cash) have no fund data and grow at the
projection's scenario rate (Base by default).

Run from the repository root:
    python "backtest/mutual funds & ETF/backtest.py"
    python "backtest/mutual funds & ETF/backtest.py" --input data/sample_inputs/p102_mid_career.json --ticker h1=VOO
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # run as a script: make the repo's `backtest` package importable
    sys.path.insert(0, str(ROOT))

from backtest import switch  # noqa: E402  (the engine; the server's /api/switch_backtest uses it too)

DEFAULT_INPUT = switch.SAMPLE


def main():
    switch.cli(__doc__, "funds", DEFAULT_INPUT)


if __name__ == "__main__":
    main()
