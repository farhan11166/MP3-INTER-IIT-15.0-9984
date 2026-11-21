"""CI vs PI projection: bad-year paths, Monte Carlo and the /api/compare service."""
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "projections" / "new"))
from assets import scenario_rate  # noqa: E402
from projection import run  # noqa: E402
from scenarios import early_bad_years, monte_carlo, random_bad_years  # noqa: E402
from server import service  # noqa: E402

DATA = json.loads((ROOT / "projections" / "new" / "sample_input.json").read_text())
BASE = next(s for s in DATA["scenarios"] if s["name"] == "Base")
ARGS = (DATA["client"], DATA["current_portfolio"], DATA["proposed_portfolio"])


def _compound(path):
    return math.prod(1 + r for r in path) ** (1 / len(path)) - 1


def test_a_path_replaces_the_class_rate_by_year():
    spec = {"id": "x", "asset_type": "ETF", "return_adjustment": 0.0, "expected_return": 0.0, "income_yield": 0.0}
    scenario = {"rates": {"EQUITY": 0.05}, "paths": {"EQUITY": [-0.2, 0.1]}}
    assert [scenario_rate(spec, scenario, t) for t in (0, 1, 5)] == [-0.2, 0.1, 0.1]
    assert scenario_rate(spec, {"rates": {"EQUITY": 0.05}}, 3) == 0.05


def test_early_bad_years_keep_the_compound_average():
    path = early_bad_years(BASE, 40, n_bad=2, size=-0.3)["paths"]["EQUITY"]
    assert path[:2] == [-0.3, -0.3] and path[2] > 0.055
    assert _compound(path) == pytest.approx(0.055)


def test_random_bad_years_repeat_with_a_seed_and_allow_any_size():
    one = random_bad_years(BASE, 30, seed=4, bad_range=(-0.9, -0.01))["paths"]["EQUITY"]
    assert one == random_bad_years(BASE, 30, seed=4, bad_range=(-0.9, -0.01))["paths"]["EQUITY"]
    assert min(one) > -1
    with pytest.raises(ValueError):
        random_bad_years(BASE, 30, bad_range=(-1.0, -0.1))
    none = random_bad_years(BASE, 30, bad_prob=0.0, normal_sd=0.0)["paths"]["EQUITY"]  # no bad years, no wobble
    assert all(r == pytest.approx(0.055) for r in none)


def test_bad_years_first_changes_the_projection_result():
    plain = run(*ARGS, [BASE])["scenarios"][0]
    early = run(*ARGS, [early_bad_years(BASE, 40, 2, -0.4)])["scenarios"][0]
    assert early["strategies"]["CI"]["ages"][60]["wealth"] < plain["strategies"]["CI"]["ages"][60]["wealth"]


def test_monte_carlo_is_paired_and_reproducible():
    one = monte_carlo(*ARGS, BASE, n_draws=20, seed=3)
    assert one == monte_carlo(*ARGS, BASE, n_draws=20, seed=3)
    assert one["draws"] == 20 and set(one["ages"]) == {60, 70, 80, 90}
    assert all(0 <= v["prob_pi_ahead"] <= 1 for v in one["ages"].values())
    assert set(one["prob_money_lasts"]) == {"CI", "PI"}


def test_compare_service_returns_all_three_methods():
    out = service.compare({"client": DATA["client"], "current_portfolio": DATA["current_portfolio"],
                           "proposed_portfolio": DATA["proposed_portfolio"], "scenarios": [BASE], "n_draws": 10})
    assert set(out) >= {"plain", "early_bad_years", "monte_carlo", "ranking"} and "Base" in out["monte_carlo"]
    assert "Proposed" in out["plain"] and "Proposed" in out["early_bad_years"]
    with pytest.raises(ValueError):
        service.compare({"client": DATA["client"]})
    with pytest.raises(ValueError):
        service.compare({**DATA, "scenarios": [BASE], "bad_year_range": [-1.5, -0.1]})


def test_ranking_lists_plain_ci_and_every_option_once():
    keep_all = [{"id": h["id"], "keep": h["id"]} for h in DATA["current_portfolio"]]
    out = service.compare({"client": DATA["client"], "current_portfolio": DATA["current_portfolio"],
                           "proposed_options": [{"name": "As proposed", "holdings": DATA["proposed_portfolio"]},
                                                {"name": "Keep everything", "holdings": keep_all}],
                           "scenarios": [BASE], "n_draws": 10})
    rank = out["ranking"]["Base"]
    names = {"Current portfolio (no change)", "As proposed", "Keep everything"}
    assert set(rank["overall"]) == set(rank["by_profit"]) == set(rank["by_reliability"]) == names
    assert len(rank["overall"]) == 3 and {r["name"] for r in rank["table"]} == names
    table = {r["name"]: r for r in rank["table"]}
    assert table["Current portfolio (no change)"]["is_current"] and table["As proposed"]["prob_ahead_of_ci"] is not None
    # keeping everything is the same as doing nothing, so it is never ahead of CI
    assert table["Keep everything"]["prob_ahead_of_ci"] == 0
    with pytest.raises(ValueError):
        service.compare({**DATA, "proposed_options": [{"name": "A", "holdings": []}, {"name": "A", "holdings": []}],
                         "scenarios": [BASE]})


SAMPLES = ROOT / "data" / "sample_inputs"


def test_intake_form_json_converts_and_gets_a_verdict_per_option():
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    data["compare"] = {"n_draws": 20}
    out = service.compare_intake(data)
    names = {o["option_name"] for o in data["proposed_options"]}
    assert set(out["options"]) == names and set(out["overall"]) == names
    assert {v["verdict"] for v in out["overall"].values()} <= {"Switch", "Keep", "Can't tell yet"}
    rows = out["ranking"]["Base"]["table"]
    assert {r["name"] for r in rows} == names | {"Current portfolio (no change)"}
    assert all(v["reasons"] for v in out["verdicts"]["Base"].values())


def test_intake_conversion_rules():
    from server.compare_intake import convert
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    client, current, options = convert(data)
    assert client["state"] == "CA" and current[0]["cost_basis"] == 10000 and current[0]["exit_fee_pct"] == 0.01
    first = options["Replace the first sleeve with a lower advisory fee"]
    assert not any("keep" in h and h["id"] == "h1" for h in first)  # a forced sell and rebuy is not a keep
    assert any(h.get("keep") == "h2" for h in first)
    half = options["Move half of the first sleeve to a lower advisory fee"]
    assert any(h.get("keep") == "h1" and h["value"] == 25000 for h in half)  # the rest of h1 is sold
    data["current_holdings"][0]["asset_class"] = "NOT_A_THING"
    with pytest.raises(ValueError):
        convert(data)
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    data["client"].pop("annual_income_need")
    with pytest.raises(ValueError):
        convert(data)


def test_verdict_thresholds():
    from server.compare_intake import verdict
    def result(ahead, lasts, ci=0.5):
        ages = {70: {"prob_ahead_of_ci": ahead, "pi_minus_ci": {"median": 1000.0}}}
        return {"CI": {"prob_money_lasts": ci}, "options": {"A": {"ages": ages, "prob_money_lasts": lasts}}}
    assert verdict(result(0.8, 0.5), [])["A"]["verdict"] == "Switch"
    assert verdict(result(0.8, 0.3), [])["A"]["verdict"] == "Can't tell yet"  # ahead but the money lasts less often
    assert verdict(result(0.2, 0.9), [])["A"]["verdict"] == "Keep"
    assert verdict(result(0.5, 0.5), [])["A"]["verdict"] == "Can't tell yet"
    held = verdict(result(0.9, 0.9), ["h1: no cost basis given, assumed equal to value"])["A"]
    assert held["verdict"] == "Can't tell yet" and any("cost basis" in r for r in held["reasons"])


def test_default_is_one_shared_bad_year_path_for_all_equity_assets():
    out = service.compare({"client": DATA["client"], "current_portfolio": DATA["current_portfolio"],
                           "proposed_portfolio": DATA["proposed_portfolio"], "scenarios": [BASE], "n_draws": 5})
    assert "correlation" not in out["monte_carlo"]["Base"]["settings"]


def test_bad_year_chance_reaches_both_engines():
    import numpy as np
    base = {"asset_type": "ETF", "amount": 1000, "years": 10, "n_paths": 400}
    usual = service.project(base)["series"]["bad_years_base"]["nominal"]["p10"][-1]
    rough = service.project({**base, "bad_year_probability": 0.5, "bad_year_range": [-0.3, -0.2]})["series"]["bad_years_base"]["nominal"]["p10"][-1]
    assert rough < usual  # more and deeper bad years, a worse bad-luck outcome
    out = service.compare({"client": DATA["client"], "current_portfolio": DATA["current_portfolio"],
                           "proposed_portfolio": DATA["proposed_portfolio"], "scenarios": [BASE], "n_draws": 30,
                           "bad_year_probability": 0.0})
    assert out["monte_carlo"]["Base"]["draws_with_no_bad_year"] == 30  # zero chance: no bad years at all
    assert np.isclose(out["monte_carlo"]["Base"]["settings"]["bad_year_probability"], 0.0)
