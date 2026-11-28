"""Deterministic annual wealth and retirement spending projections."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from typing import Sequence

from core.inflation import DEFAULT_INFLATION
from core.retirement_rule import SURVIVAL_AGE, last_funded_age

DEFAULT_EVAL_AGES = (60, 70, 80, 90)


@dataclass(frozen=True)
class Projection:
    """Opening balances are nominal; real_snapshots restate them in today's dollars.

    withdrawals holds the planned nominal portfolio withdrawal in each snapshot year
    (zero before retirement), so withdrawals / snapshots is the implied withdrawal rate.
    """

    snapshots: dict[int, float]
    first_unfunded_age: int | None
    real_snapshots: dict[int, float] = field(default_factory=dict)
    withdrawals: dict[int, float] = field(default_factory=dict)
    last_funded_age: int = SURVIVAL_AGE - 1  # the last age whose withdrawal must be paid (core/retirement_rule.py)

    @property
    def survival_prob_age_90(self) -> float:
        """1 if this deterministic path pays every withdrawal before age 90 (ages up to 89), so the money lasts to
        age 90, the same rule as the Monte Carlo. A shortfall in the year of age 90 or later does not fail it."""
        return float(self.first_unfunded_age is None or self.first_unfunded_age > self.last_funded_age)


def project_retirement(
    principal: float, net_cagr: float, *,
    current_age: int, retirement_age: int, eval_ages: Sequence[int] = DEFAULT_EVAL_AGES,
    annual_income_need: float = 0.0, other_retire_income: float = 0.0,
    inflation_assumption: float = DEFAULT_INFLATION, guaranteed_annuity_income: float = 0.0,
) -> Projection:
    """Project wealth at the start of each requested age and test that the money lasts to age 90.

    Growth and withdrawals during age A affect the opening balance at age A+1.
    Guaranteed income is a level annual payment independent of portfolio wealth.
    Balances are nominal. Real values divide by (1 + inflation) ** (age - current_age),
    i.e. they are in today's dollars at current_age.
    """
    if not 18 <= current_age <= 120 or not 18 <= retirement_age <= 120:
        raise ValueError("Current and retirement ages must be between 18 and 120")
    if any(not 18 <= age <= 120 for age in eval_ages):
        raise ValueError("Evaluation ages must be between 18 and 120")
    money = (principal, annual_income_need, other_retire_income, guaranteed_annuity_income)
    if any(not isfinite(amount) or amount < 0 for amount in money):
        raise ValueError("Projection balances and cash flows must be finite and nonnegative")
    if not isfinite(net_cagr) or net_cagr < -1 or not isfinite(inflation_assumption) or inflation_assumption <= -1:
        raise ValueError("Invalid growth or inflation assumption")

    snapshots: dict[int, float] = {}
    real_snapshots: dict[int, float] = {}
    withdrawals: dict[int, float] = {}
    requested = set(eval_ages or DEFAULT_EVAL_AGES)
    last_age = max(90, *requested)
    wealth = principal
    first_unfunded = None
    for age in range(current_age, last_age + 1):
        price_level = (1 + inflation_assumption) ** (age - current_age)
        withdrawal = 0.0
        if age >= retirement_age:
            withdrawal = max(0.0, (annual_income_need - other_retire_income) * price_level - guaranteed_annuity_income)
        if age in requested:
            snapshots[age] = wealth
            real_snapshots[age] = wealth / price_level
            withdrawals[age] = withdrawal
        wealth *= 1 + net_cagr
        if age >= retirement_age:
            if first_unfunded is None and withdrawal > wealth:
                first_unfunded = age
            wealth = max(0.0, wealth - withdrawal)
    return Projection(snapshots, first_unfunded, real_snapshots, withdrawals, last_funded_age(current_age))
