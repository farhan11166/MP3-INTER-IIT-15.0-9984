"""Account types on the intake form, and Roth conversion plans: all at once against a bracket at a time."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import recommend  # noqa: E402,F401  (puts projections/new on sys.path)
from projection import run  # noqa: E402
from taxes import FED_BRACKETS, bracket_top  # noqa: E402
from server import compare_intake as intake  # noqa: E402

DEMO = ROOT / "data" / "sample_inputs" / "demos" / "d305_traditional_ira_roth_question.json"
CLIENT = {"current_age": 60, "retirement_age": 65, "annual_income_need": 60000, "filing_status": "MFJ", "state": "FL",
          "earned_income": 90000, "social_security": 30000, "eval_ages": [65, 75, 90]}
CURRENT = [{"id": "ira", "asset_type": "ETF", "account": "TRAD_IRA", "value": 600000, "name": "VTI"},
           {"id": "cash", "asset_type": "MONEY_MARKET", "account": "TAXABLE", "value": 150000, "income_yield": 0.04}]
BASE = [{"name": "Base", "rates": {"EQUITY": 0.08, "CASH": 0.04}}]


def _pi(plan):
    return [{"id": "ira", "keep": "ira", **({"roth_conversion": plan} if plan else {})}, {"id": "cash", "keep": "cash"}]


def _strategy(plan):
    return run(CLIENT, CURRENT, _pi(plan), BASE)["scenarios"][0]["strategies"]["PI"]


def test_bracket_top_reads_the_federal_table():
    assert bracket_top("MFJ", 0.12, 1.0) == FED_BRACKETS["MFJ"][2][0]       # the 22% bracket starts where the 12% one ends
    assert bracket_top("SINGLE", 0.22, 1.1) == pytest.approx(FED_BRACKETS["SINGLE"][3][0] * 1.1)
    assert bracket_top("MFJ", 0.37, 1.0) == float("inf")
    with pytest.raises(ValueError):
        bracket_top("MFJ", 0.19, 1.0)


def test_convert_everything_now_moves_the_whole_ira_in_year_one_and_taxes_it_as_ordinary_income():
    s = _strategy({"years": 1, "bracket": None})
    first = s["yearly"][0]
    assert first["roth_converted"] == pytest.approx(600000 * 1.08)          # converted after the year's growth
    assert first["roth_conversion_tax"] > 0.24 * first["roth_converted"] * 0.8   # most of it lands in the 24%+ brackets
    assert all(r["roth_converted"] == 0 for r in s["yearly"][1:])
    end = s["ages"][90]
    assert end["traditional_balance"] == 0 and end["roth_balance"] > 0
    assert end["cumulative_roth_converted"] == pytest.approx(first["roth_converted"])
    assert end["after_tax_wealth"] == pytest.approx(end["wealth"])          # nothing is owed on Roth money


def test_filling_a_bracket_never_takes_taxable_income_above_its_top():
    from taxes import Income, TaxContext, tax_breakdown
    s = _strategy({"years": 30, "bracket": 0.22})
    rows = [r for r in s["yearly"] if r["roth_converted"] > 0]
    assert 3 <= len(rows) <= 8                                              # a few years, not one and not thirty
    # year one: salary 90,000 plus the cash interest (150,000 x 4%) plus the conversion fits under the top of the 22% bracket
    first = rows[0]
    ctx = TaxContext("MFJ", "FL", 60, 2026, 1.0)
    taxable = tax_breakdown(Income(ordinary=90000 + 150000 * 0.04 + first["roth_converted"]), ctx)["taxable_ordinary"]
    assert taxable <= bracket_top("MFJ", 0.22, 1.0) + 1
    assert taxable >= bracket_top("MFJ", 0.22, 1.0) - 1                    # and it fills the bracket, not less
    assert s["ages"][90]["traditional_balance"] == 0                        # finished well before 90


def test_a_bracket_at_a_time_beats_all_at_once_for_this_client():
    none, lump, staged = (_strategy(p)["ages"][90] for p in (None, {"years": 1, "bracket": None}, {"years": 30, "bracket": 0.22}))
    assert staged["after_tax_wealth"] > lump["after_tax_wealth"]
    assert staged["cumulative_roth_conversion_tax"] < lump["cumulative_roth_conversion_tax"]
    assert none["traditional_balance"] > 0 and staged["traditional_balance"] == 0


def test_conversion_plan_is_refused_outside_a_traditional_ira():
    bad = [{"id": "ira", "keep": "ira"}, {"id": "cash", "keep": "cash", "roth_conversion": {"years": 5, "bracket": 0.22}}]
    with pytest.raises(ValueError, match="only for a traditional IRA"):
        run(CLIENT, CURRENT, bad, BASE)
    with pytest.raises(ValueError, match="years"):
        run(CLIENT, CURRENT, _pi({"years": 0, "bracket": 0.22}), BASE)


def test_intake_account_change_is_a_funded_move_and_the_dropdown_becomes_a_plan():
    data = json.loads(DEMO.read_text(encoding="utf-8"))
    client, current, options = intake.convert(data)
    assert current[0]["account"] == "TRAD_IRA" and current[1]["account"] == "TAXABLE"
    staged = options["Convert the IRA a bracket at a time (22%)"]
    kept = next(h for h in staged if h.get("keep") == "h1")
    assert kept["roth_conversion"] == {"years": 30, "bracket": 0.22}
    now = options["Convert the whole IRA to a Roth now"]
    bought = next(h for h in now if h.get("keep") is None)
    assert bought["account"] == "ROTH_IRA" and bought["funded_from"] == "TRAD_IRA"
    data["proposed_options"][0]["holdings"][0]["roth_conversion_bracket"] = "all"
    assert next(h for h in intake.convert(data)[2]["Convert the IRA a bracket at a time (22%)"] if h.get("keep") == "h1")["roth_conversion"] == {"years": 1, "bracket": None}


def test_roth_service_compares_the_plans_against_keeping_the_ira():
    from server.roth import roth_intake
    data = json.loads(DEMO.read_text(encoding="utf-8"))
    out = roth_intake({**data, "roth": {"n_draws": 20}})
    assert out["status"] == "ok" and [p["name"] for p in out["plans"]][0] == "Convert everything now"
    assert len(out["plans"]) == 4 and out["ira_holdings"][0]["id"] == "h1"
    lump, staged = out["plans"][0], out["plans"][2]
    assert lump["years_converting"] == 1 and lump["tax_now"] > staged["tax_now"]
    assert staged["conversion_tax_total"] < lump["conversion_tax_total"]
    assert out["verdict"] == "Convert" and out["winner"] != "Convert everything now"
    for p in out["plans"]:
        assert 0 <= p["prob_ahead"] <= 1 and set(p["by_scenario"]) == {"Bear", "Base", "Bull"}
    json.dumps(out, allow_nan=False)                                        # a browser rejects Infinity and NaN
    assert "37%" not in out["bracket_tops_this_year"] and out["bracket_tops_this_year"]["22%"] > 0
    no_ira = {**data, "current_holdings": [data["current_holdings"][1]], "proposed_options": []}
    assert roth_intake(no_ira)["status"] == "none"


def test_recommender_tries_conversions_and_the_winner_round_trips_through_the_form_format():
    from recommend import moves as M
    from recommend.intake_format import option_from_moves
    data = json.loads(DEMO.read_text(encoding="utf-8"))
    client, current, _ = intake.convert(data)
    found = [m for m in M.generate(client, current) if m["kind"] == "CONVERT"]
    assert [m["conversion"]["bracket"] for m in found] == [0.12, 0.22, 0.24]
    plan = M.plan(current, [found[1]])
    assert next(h for h in plan if h["id"] == "h1")["roth_conversion"] == found[1]["conversion"]
    option = option_from_moves(data, [found[1]], "Roth")
    row = next(r for r in option["holdings"] if r["replaces"] == "h1")
    assert row["roth_conversion"] == found[1]["conversion"] and row["account_tax_wrapper"] == "TRAD_IRA"
    back = intake.convert({**data, "proposed_options": [option]})[2]["Roth"]
    assert next(h for h in back if h.get("keep") == "h1")["roth_conversion"] == found[1]["conversion"]


def test_route_is_registered():
    from server.app import ROUTES
    assert "/api/roth_intake" in ROUTES


def test_roth_service_says_none_at_the_last_age_and_names_plans_that_convert_nothing():
    from server.roth import roth_intake
    data = json.loads(DEMO.read_text(encoding="utf-8"))
    data["client"].update(current_age=90, retirement_age=90, eval_ages=[90])
    out = roth_intake({**data, "roth": {"n_draws": 5}})
    assert out["status"] == "none" and "already 90" in out["note"]
    # a pension that fills the 24% bracket in every year: no bracket-at-a-time plan converts anything
    data = json.loads(DEMO.read_text(encoding="utf-8"))
    data["client"].update(current_earned_income=900000, other_retire_income=900000)
    out = roth_intake({**data, "roth": {"n_draws": 5}})
    assert out["status"] == "ok" and all(p["converted_total"] == 0 for p in out["plans"][1:])
    assert any("converts anything" in r for r in out["reasons"]) and out["winner"] != "Fill the 12% bracket each year"


def test_roth_winner_must_itself_pass_the_65_percent_rule(monkeypatch):
    import scenarios
    from server.roth import roth_intake
    data = json.loads(DEMO.read_text(encoding="utf-8"))
    last = max(data["client"]["eval_ages"])

    def fake_mc(client, current, options, scenario, n_draws, seed, sampler=None):
        wins = {"Convert everything now": (0.2, -100000.0), "Fill the 12% bracket each year": (0.60, 561000.0),
                "Fill the 22% bracket each year": (0.90, 289000.0), "Fill the 24% bracket each year": (0.55, 200000.0)}
        return {"CI": {"prob_money_lasts": 1.0},
                "options": {name: {"prob_money_lasts": 1.0, "ages": {last: {"prob_ahead_of_ci": ahead, "pi_minus_ci": {"median": med, "p10": med / 2}}}}
                            for name, (ahead, med) in wins.items()}}
    monkeypatch.setattr(scenarios, "monte_carlo_options", fake_mc)
    out = roth_intake({**data, "roth": {"n_draws": 5}})
    assert out["verdict"] == "Convert" and out["winner"] == "Fill the 22% bracket each year"
