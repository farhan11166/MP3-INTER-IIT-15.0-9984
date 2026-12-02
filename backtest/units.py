"""Units of the rate fields in an intake row, and the check that catches a percent typed where a decimal belongs.

Every rate in JSON and CSV input is a DECIMAL, whatever its name: 0.0075 is 0.75%. That includes the fields that end in
_pct (exit_surrender_pct, free_withdrawal_pct, tax_drag_turnover_pct). The one exception is surrender_schedule, a
list typed by a person as percents per contract year ("7, 6, 5, 0"); parse_schedule in annuity_terms reads it.

The page converts what the advisor types (percents) to decimals before it sends anything, so a page run never trips
this check; a hand-written file that says advisory_fee: 0.75 meaning 0.75% does, instead of running at 75% a year.
"""
from __future__ import annotations

import math

# field: (lowest, highest) plausible decimal. Above the ceiling the value is almost surely a percent.
RATE_LIMITS = {
    "expense_ratio": (0.0, 0.10),           # a yearly fund cost; the dearest funds charge about 3%
    "advisory_fee": (0.0, 0.10),            # a yearly advisory or wrap fee; typical 0.5% to 2%
    "contract_fee": (0.0, 0.10),            # a yearly annuity contract fee
    "me_fee": (0.0, 0.10),
    "rider_fee": (0.0, 0.10),
    "tax_drag_turnover_pct": (0.0, 0.10),   # yearly tax drag from fund turnover
    "exit_surrender_pct": (0.0, 0.25),      # one-time CDSC or surrender charge
    "free_withdrawal_pct": (0.0, 1.0),      # share of the contract withdrawable free each year
    "withdrawal_rate_rule": (0.0, 1.0),     # initial withdrawal benchmark, as a share of the portfolio
    "fixed_rate": (0.0, 0.25),              # a fixed annuity's guaranteed yearly rate
    "payout_rate": (0.0, 0.25),             # paid per payout, as a share of the premium
    "cap_rate": (0.0, 1.0),
    "floor_rate": (-0.5, 0.5),
    "participation_rate": (0.0, 3.0),
}


def check_rate_units(row: dict, where: str = "") -> None:
    """Refuse a rate outside its plausible decimal range, saying what was probably meant."""
    for key, (low, high) in RATE_LIMITS.items():
        raw = row.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        try:
            value = float(str(raw).replace(",", "")) if not isinstance(raw, (int, float)) else float(raw)
        except ValueError:
            raise ValueError(f"{where}{key} must be a number, not {raw!r}") from None
        if isinstance(raw, bool) or not math.isfinite(value):
            raise ValueError(f"{where}{key} must be a finite number")
        if low <= value <= high:
            continue
        hint = (f" It reads as {value:.0%}. Rates are decimals: for {value:g}% enter {value / 100:g}."
                if value > high and value / 100 <= high else f" Rates are decimals (0.0075 means 0.75%).")
        raise ValueError(f"{where}{key} = {value:g} is outside {low:g} to {high:g}.{hint}")
