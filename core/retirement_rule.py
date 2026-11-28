"""When does the money "last to age 90"? One rule, shared by every engine that tests it.

Each year the balance grows and then pays that year's withdrawal (the withdrawal for age A is paid at the end of the year
of age A). The money LASTS TO the horizon age (90) when every withdrawal for an age BEFORE the horizon is paid in full:
ages 70, 71, ..., 89 are 20 withdrawals, and the balance at the start of age 90 (the "wealth at age 90" shown everywhere)
is not negative. A shortfall in the year of age 90 itself is outside the horizon.

A client who is already at or past the horizon has no years left before it, so the current year's withdrawal is the one
tested, instead of nothing at all.

Used by:
  backtest.projection.project_retirement      survival_prob_age_90 and the funding test of the backtest
  core.asset_projection.retirement_outcome    the Monte Carlo (also the copies in projections/S&P500 and projections/TBill)
  core.asset_projection.ProjectionResult.retirement_funding   the portfolio funding card
  projections/new/projection.py (simulate)    the after-tax comparison, which tests ages up to end_age - 1 the same way
"""
from __future__ import annotations

SURVIVAL_AGE = 90


def last_funded_age(current_age: int, horizon: int = SURVIVAL_AGE) -> int:
    """The last age whose withdrawal must be paid for the money to last to `horizon`."""
    return max(horizon - 1, current_age)


def withdrawals_tested(start_age: int, horizon: int = SURVIVAL_AGE) -> int:
    """How many withdrawals the rule tests from `start_age`: 20 from age 70 to 90."""
    return last_funded_age(start_age, horizon) - start_age + 1
