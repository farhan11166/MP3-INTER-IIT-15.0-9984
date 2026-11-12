"""Deterministic annual wealth and retirement spending projections."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Sequence

DEFAULT_EVAL_AGES = (60, 70, 80, 90)


@dataclass(frozen=True)
class Projection:
    snapshots: dict[int, float]
    first_unfunded_age: int | None

    @property
    def survival_prob_age_90(self) -> float:
        """Report whether this deterministic path funds spending through age 90."""
        return float(self.first_unfunded_age is None or self.first_unfunded_age > 90)


def project_retirement(
    principal: float, net_cagr: float, *,
    current_age: int, retirement_age: int, eval_ages: Sequence[int] = DEFAULT_EVAL_AGES,
    annual_income_need: float = 0.0, other_retire_income: float = 0.0,
    inflation_assumption: float = 0.0, guaranteed_annuity_income: float = 0.0,
) -> Projection:
    """Project wealth at the start of each requested age and test funding through 90.

    Growth and withdrawals during age A affect the opening balance at age A+1.
    Guaranteed income is a level annual payment independent of portfolio wealth.
    """
    if not 0 <= current_age <= 120 or not 0 <= retirement_age <= 120:
        raise ValueError("Current and retirement ages must be between 0 and 120")
    if any(not 0 <= age <= 120 for age in eval_ages):
        raise ValueError("Evaluation ages must be between 0 and 120")
    money = (principal, annual_income_need, other_retire_income, guaranteed_annuity_income)
    if any(not isfinite(amount) or amount < 0 for amount in money):
        raise ValueError("Projection balances and cash flows must be finite and nonnegative")
    if not isfinite(net_cagr) or net_cagr < -1 or not isfinite(inflation_assumption) or inflation_assumption <= -1:
        raise ValueError("Invalid growth or inflation assumption")

    snapshots: dict[int, float] = {}
    requested = set(eval_ages or DEFAULT_EVAL_AGES)
    last_age = max(90, *requested)
    wealth = principal
    first_unfunded = None
    for age in range(current_age, last_age + 1):
        if age in requested:
            snapshots[age] = wealth
        wealth *= 1 + net_cagr
        if age >= retirement_age:
            inflation = (1 + inflation_assumption) ** (age - current_age)
            withdrawal = max(0.0, (annual_income_need - other_retire_income) * inflation - guaranteed_annuity_income)
            if first_unfunded is None and withdrawal > wealth:
                first_unfunded = age
            wealth = max(0.0, wealth - withdrawal)
    return Projection(snapshots, first_unfunded)
