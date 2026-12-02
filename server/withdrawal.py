"""Test lower retirement spending on the same paths as the after-tax comparison."""
from __future__ import annotations

import random
import statistics
from math import expm1, fsum, log1p

from core.retirement_rule import SURVIVAL_AGE, last_funded_age
import scoring  # noqa: F401  (adds the existing projection modules to the import path)
from server.cache import memoize_by_payload
from server.service import _number
from projection import build_portfolio, check_client, simulate
from scenarios import (BAD_YEAR_PROB, BAD_YEAR_RANGE, NORMAL_YEAR_SD, CI_NAME, _base_rate, _check_range,
                       _draw, _horizon, _with_path)

SPENDING_STEP = 100  # Annual budget search, in today's dollars


def _initial_draw_rate(result: dict) -> float | None:
    row = next((year for year in result["yearly"] if year["retired"]), None)
    if row is None or row["wealth_start"] <= 0:
        return None
    cash_need = max(0.0, row["spending"] + row["taxes"] + row["premiums"] - row["guaranteed_income"])
    return cash_need / row["wealth_start"]


def _evaluate(client, current, option, draws, spending, *, explain=False):
    trial = {**client, "annual_income_need": spending}
    failures, rates, notes = [], [], []
    age = int(client["current_age"])
    for index, draw in enumerate(draws):
        positions, day1 = build_portfolio(current, option, age, gross=False)
        result = simulate(trial, positions, day1, draw, gross=False, funding_only=True)
        notes = day1.notes
        failure = result["first_shortfall_age"]
        if failure is not None:
            # The simulator stops in the first year it cannot fully fund.
            row = result["yearly"][-1]
            before = result["yearly"][:-1]
            failures.append((index, {**row, "previous_years": {
                key: sum(year[key] / (1 + draw.get("inflation", trial["inflation"])) ** (year["age"] - age)
                         for year in before)
                for key in ("spending", "guaranteed_income", "taxes", "fees_and_charges", "investment_gain_before_fees")
            }}))
        rate = _initial_draw_rate(result)
        if rate is not None:
            rates.append(rate)
    example = None
    if failures:
        index, example = sorted(failures, key=lambda item: item[1]["age"])[len(failures) // 2]
        if explain:
            example["sensitivity"] = _shortfall_sensitivity(trial, current, option, draws[index])
    return {
        "annual_spending": spending,
        "probability": (len(draws) - len(failures)) / len(draws),
        "average_shortfall_age": statistics.fmean(row["age"] for _, row in failures) if failures else None,
        "example_shortfall": example,
        "median_initial_withdrawal_rate": statistics.median(rates) if rates else None,
        "paths_with_initial_rate": len(rates),
        "notes": notes,
    }


def _shortfall_sensitivity(client, current, option, draw):
    """Change one assumption at a time for the example path, using the same cash-flow rules."""
    path = draw["paths"]["EQUITY"]
    smooth_rate = expm1(fsum(log1p(rate) for rate in path) / len(path))
    scenarios = {
        "zero_inflation": {**draw, "inflation": 0.0},
        "no_ongoing_fees": draw,
        "smooth_equity": _with_path(draw, [smooth_rate] * len(path), "smooth equity"),
    }
    result = {}
    for label, scenario in scenarios.items():
        positions, day1 = build_portfolio(current, option, client["current_age"], gross=False)
        if label == "no_ongoing_fees":
            for position in positions:
                position.spec.update(expense_ratio=0.0, advisory_fee=0.0, contract_fee=0.0)
        run = simulate(client, positions, day1, scenario, gross=False, funding_only=True)
        result[label] = run["first_shortfall_age"]
    return result


def _estimate(client, current, option, draws, spending, target):
    baseline = _evaluate(client, current, option, draws, spending, explain=True)
    if baseline["probability"] >= target:
        return {"baseline": baseline, "suggested": None, "status": "meets_target"}
    best = _evaluate(client, current, option, draws, 0.0)
    if best["probability"] < target:
        return {"baseline": baseline, "suggested": None, "status": "no_feasible_reduction", "zero_spending": best}
    low, high = 0, int(spending // SPENDING_STEP)
    while low < high:
        mid = (low + high + 1) // 2
        trial = _evaluate(client, current, option, draws, mid * SPENDING_STEP)
        if trial["probability"] >= target:
            low, best = mid, trial
        else:
            high = mid - 1
    return {"baseline": baseline, "suggested": best, "status": "lower_spending"}


@memoize_by_payload()
def estimate_intake(payload: dict) -> dict:
    from server import compare_intake as intake

    client, current, options = intake.convert(payload)
    client = check_client(client)
    if max(client["current_age"], client["retirement_age"]) > last_funded_age(client["current_age"]):
        return {"unavailable": "The entered retirement age is outside the funding window through age 90."}
    compare = payload.get("compare") or {}
    settings = payload.get("withdrawal") or {}
    if not isinstance(compare, dict) or not isinstance(settings, dict):
        raise ValueError("compare and withdrawal settings must be objects")
    spending = _number(client, "annual_income_need", 0.0, 0.0, 1e13)
    target = _number(settings, "success_target", 0.90, 0.01, 1.0)
    count = int(_number(compare, "n_draws", 200, 1, 500))
    seed = int(_number(compare, "seed", 7, 0, 2**31))
    bad_prob = _number(compare, "bad_year_probability", BAD_YEAR_PROB, 0, 0.99)
    bad_range = _check_range(compare.get("bad_year_range", BAD_YEAR_RANGE))
    scenarios = compare.get("scenarios") or intake.DEFAULT_SCENARIOS
    scenario = next((s for s in scenarios if s.get("name") == "Base"), scenarios[0])
    rng = random.Random(seed)
    draws = []
    for _ in range(count):
        path, _ = _draw(_base_rate(scenario), _horizon(client), rng, bad_prob, bad_range, NORMAL_YEAR_SD)
        draws.append(_with_path(scenario, path, "draw"))
    return {
        "target": target, "draws": count, "scenario": scenario.get("name") or "Base",
        "horizon_age": SURVIVAL_AGE, "spending_step": SPENDING_STEP,
        "portfolios": [{"name": name, **_estimate(client, current, option, draws, spending, target)}
                       for name, option in [(CI_NAME, None), *options.items()]],
    }
