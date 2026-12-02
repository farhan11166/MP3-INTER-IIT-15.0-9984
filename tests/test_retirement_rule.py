"""One survival rule: the money lasts to age 90 when every withdrawal for an age before 90 is paid (core/retirement_rule.py).

Ages 70..89 are 20 withdrawals. The engines used to disagree by one year: the Monte Carlo tested 20 withdrawals while
the backtest and the funding card also needed the one at age 90, so with no growth and 4.9% a year withdrawn the
Monte Carlo said the money lasted and the backtest said it failed at 90."""
import importlib
import sys
from pathlib import Path

import numpy as np
import pytest

from backtest.projection import project_retirement
from core.asset_projection import ProjectionResult, retirement_outcome
from core.retirement_rule import SURVIVAL_AGE, last_funded_age, withdrawals_tested

ROOT = Path(__file__).resolve().parent.parent
START = 100_000


def monte_carlo(rate):
    return retirement_outcome(np.ones((3, 22)), 70, 90, rate, 0.0)["prob_last_to_end_age"]


def backtest(rate):
    return project_retirement(START, 0.0, current_age=70, retirement_age=70, annual_income_need=START * rate,
                              inflation_assumption=0.0).survival_prob_age_90


def funding_card(rate):
    paths = np.ones((2, 22)) * START
    return ProjectionResult("t", START, paths, inflation=0.0).retirement_funding(70, 70, START * rate)[
        "probability_through_age_90"]


def after_tax(rate):
    sys.path.insert(0, str(ROOT / "projections" / "new"))
    try:
        from projection import run
    finally:
        sys.path.pop(0)
    client = {"current_age": 70, "retirement_age": 70, "annual_income_need": START * rate, "inflation": 0.0,
              "eval_ages": [70, 80, 90]}
    holding = {"id": "h1", "asset_type": "MONEY_MARKET", "account": "TAXABLE", "value": START, "cost_basis": START,
               "income_yield": 0.0}
    scenario = {"name": "Flat", "inflation": 0.0, "rates": {"CASH": 0.0}}
    block = run(client, [holding], [{"id": "h1", "keep": "h1"}], [scenario])["scenarios"][0]
    return block["strategies"]["CI"]["first_shortfall_age"]


def test_the_rule_is_twenty_withdrawals_from_seventy_to_ninety():
    assert SURVIVAL_AGE == 90
    assert [last_funded_age(a) for a in (50, 70, 89)] == [89, 89, 89]
    assert last_funded_age(90) == 90 and last_funded_age(95) == 95      # already at the horizon: the current year
    assert withdrawals_tested(70) == 20 and withdrawals_tested(60) == 30 and withdrawals_tested(90) == 1


def test_every_engine_agrees_with_no_growth_at_4_9_percent_and_at_5_1_percent():
    # 20 x 4.9% = 98% of the start: the money lasts. 20 x 5.1% = 102%: it runs out in the year of age 89
    assert monte_carlo(0.049) == backtest(0.049) == funding_card(0.049) == 1.0
    assert after_tax(0.049) is None
    assert monte_carlo(0.051) == backtest(0.051) == funding_card(0.051) == 0.0
    assert after_tax(0.051) == 89


def test_a_shortfall_in_the_year_of_age_90_does_not_fail_the_backtest_but_is_still_reported():
    p = project_retirement(START, 0.0, current_age=70, retirement_age=70, annual_income_need=START * 0.049,
                           inflation_assumption=0.0)
    assert p.first_unfunded_age == 90 and p.survival_prob_age_90 == 1.0   # the 21st withdrawal is short, outside the horizon
    q = project_retirement(START, 0.0, current_age=70, retirement_age=70, annual_income_need=START * 0.051,
                           inflation_assumption=0.0)
    assert q.first_unfunded_age == 89 and q.survival_prob_age_90 == 0.0


def test_a_client_already_at_ninety_is_still_tested_for_the_current_year():
    paths = np.ones((2, 5)) * 100.0
    assert ProjectionResult("t", 100, paths, inflation=0.0).retirement_funding(90, 90, 150)["probability_through_age_90"] == 0
    assert ProjectionResult("t", 100, paths, inflation=0.0).retirement_funding(90, 90, 50)["probability_through_age_90"] == 1


def test_spending_estimate_uses_the_age_90_boundary():
    from server.withdrawal import estimate_intake

    data = {
        "client": {"current_age": 70, "retirement_age": 70, "annual_income_need": 5500,
                   "inflation_assumption": 0.0, "eval_ages": [90, 92]},
        "current_holdings": [{"holding_id": "h", "asset_class": "MONEY_MARKET",
                              "current_market_value": 100000, "cost_basis": 100000}],
        "proposed_options": [{"option_name": "Keep", "holdings": []}],
        "compare": {"n_draws": 5, "scenarios": [{"name": "Base", "rates": {"CASH": 0.0}}]},
    }
    result = estimate_intake(data)
    current, keep = result["portfolios"]
    assert current["baseline"] == keep["baseline"] and current["suggested"] == keep["suggested"]
    assert current["baseline"]["average_shortfall_age"] == 88
    assert current["baseline"]["example_shortfall"]["shortfall"] == pytest.approx(4500)
    assert current["baseline"]["example_shortfall"]["sensitivity"] == dict.fromkeys(
        ("zero_inflation", "no_ongoing_fees", "smooth_equity"), 88)
    assert current["baseline"]["median_initial_withdrawal_rate"] == pytest.approx(0.055)
    assert current["suggested"]["annual_spending"] == 5000
    assert current["suggested"]["probability"] == 1
    for budget, expected in ((5000, 1), (5100, 0)):
        trial = {**data, "client": {**data["client"], "annual_income_need": budget}}
        assert estimate_intake(trial)["portfolios"][0]["baseline"]["probability"] == expected


def test_the_copies_of_retirement_outcome_in_the_standalone_scripts_follow_the_same_rule():
    rng = np.random.default_rng(5)
    levels = np.cumprod(1 + rng.normal(0.01, 0.15, (200, 21)), axis=1)
    levels = np.hstack([np.ones((200, 1)), levels])
    reference = retirement_outcome(levels, 70, 90, 0.04, 0.0)
    for folder, module in (("projections/S&P500", "sp_projection.reporting"), ("projections/TBill", "simulation")):
        sys.path.insert(0, str(ROOT / folder))
        try:
            sys.modules.pop(module, None)
            copy = importlib.import_module(module).retirement_outcome(levels, 70, 90, 0.04, 0.0)
        except ImportError:
            pytest.skip(f"{module} needs libraries that are not installed")
        finally:
            sys.path.pop(0)
        assert copy["prob_last_to_end_age"] == reference["prob_last_to_end_age"], module
        np.testing.assert_array_equal(copy["run_out_age_by_path"], reference["run_out_age_by_path"])
