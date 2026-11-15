"""Deterministic annual wealth and retirement spending projections."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from typing import Sequence

DEFAULT_EVAL_AGES = (60, 70, 80, 90)


@dataclass(frozen=True)
class Projection:
    """Opening balances are nominal; real_snapshots restate them in today's dollars.

    withdrawals holds the planned nominal withdrawal from the client's balances in each
    snapshot year (zero before retirement), so withdrawals / snapshots is the implied
    withdrawal rate. Guaranteed income an insurer pays after a contract is spent is not
    a withdrawal.
    """

    snapshots: dict[int, float]
    first_unfunded_age: int | None
    real_snapshots: dict[int, float] = field(default_factory=dict)
    withdrawals: dict[int, float] = field(default_factory=dict)

    @property
    def survival_prob_age_90(self) -> float:
        """Report whether this deterministic path funds spending through age 90."""
        return float(self.first_unfunded_age is None or self.first_unfunded_age > 90)


def project_retirement(
    principal: float, net_cagr: float, *,
    current_age: int, retirement_age: int, eval_ages: Sequence[int] = DEFAULT_EVAL_AGES,
    annual_income_need: float = 0.0, other_retire_income: float = 0.0,
    inflation_assumption: float = 0.0, guaranteed_annuity_income: float = 0.0,
    guaranteed_principal: float = 0.0, guaranteed_cagr: float = 0.0,
) -> Projection:
    """Project wealth at the start of each requested age and test funding through 90.

    Growth and withdrawals during age A affect the opening balance at age A+1.
    Guaranteed income is a level annual payment, taken only up to the spending need.
    guaranteed_principal is the part of principal held in the contracts that pay it. All of
    principal grows at net_cagr; the contract value is tracked alongside at guaranteed_cagr
    only to decide who pays the income. While the contract has value the income is a
    withdrawal from the client's own wealth; once it is spent the insurer keeps paying.
    With no guaranteed_principal the income comes from outside the portfolio.
    Balances are nominal. Real values divide by (1 + inflation) ** (age - current_age),
    i.e. they are in today's dollars at current_age.
    """
    if not 18 <= current_age <= 120 or not 18 <= retirement_age <= 120:
        raise ValueError("Current and retirement ages must be between 18 and 120")
    if any(not 18 <= age <= 120 for age in eval_ages):
        raise ValueError("Evaluation ages must be between 18 and 120")
    money = (principal, annual_income_need, other_retire_income, guaranteed_annuity_income, guaranteed_principal)
    if any(not isfinite(amount) or amount < 0 for amount in money):
        raise ValueError("Projection balances and cash flows must be finite and nonnegative")
    if guaranteed_principal > principal + 1e-9:
        raise ValueError("Guaranteed principal cannot exceed total principal")
    rates = (net_cagr, guaranteed_cagr)
    if (any(not isfinite(rate) or rate < -1 for rate in rates)
            or not isfinite(inflation_assumption) or inflation_assumption <= -1):
        raise ValueError("Invalid growth or inflation assumption")

    snapshots: dict[int, float] = {}
    real_snapshots: dict[int, float] = {}
    withdrawals: dict[int, float] = {}
    requested = set(eval_ages or DEFAULT_EVAL_AGES)
    last_age = max(90, *requested)
    wealth = principal
    contract = min(guaranteed_principal, principal)  # part of wealth, not an addition to it
    first_unfunded = None
    for age in range(current_age, last_age + 1):
        price_level = (1 + inflation_assumption) ** (age - current_age)
        need = income = 0.0
        if age >= retirement_age:
            need = max(0.0, (annual_income_need - other_retire_income) * price_level)
            income = min(guaranteed_annuity_income, need)
        grown = wealth * (1 + net_cagr)
        contract = min(contract * (1 + guaranteed_cagr), grown)
        from_contract = min(income, contract)
        withdrawal = need - (income - from_contract)  # the insurer pays what the contract cannot
        if age in requested:
            snapshots[age] = wealth
            real_snapshots[age] = wealth / price_level
            withdrawals[age] = withdrawal
        wealth = grown
        if age >= retirement_age:
            if first_unfunded is None and withdrawal > wealth:
                first_unfunded = age
            wealth = max(0.0, wealth - withdrawal)
        # Spending above the guaranteed amount can also use up the contract's value.
        contract = min(contract - from_contract, wealth)
    return Projection(snapshots, first_unfunded, real_snapshots, withdrawals)
