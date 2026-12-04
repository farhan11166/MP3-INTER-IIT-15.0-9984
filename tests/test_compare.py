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
from scenarios import monte_carlo  # noqa: E402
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


def _sampler():
    from server.service import history_model
    return history_model(ARGS[1], [ARGS[2]], [BASE]).sampler(BASE)


def test_monte_carlo_is_paired_and_reproducible():
    one = monte_carlo(*ARGS, BASE, n_draws=20, seed=3, sampler=_sampler())
    assert one == monte_carlo(*ARGS, BASE, n_draws=20, seed=3, sampler=_sampler())
    with pytest.raises(ValueError, match="sampler"):
        monte_carlo(*ARGS, BASE, n_draws=5, seed=3)
    assert one["draws"] == 20 and set(one["ages"]) == {60, 70, 80, 90}
    assert all(0 <= v["prob_pi_ahead"] <= 1 for v in one["ages"].values())
    assert set(one["prob_money_lasts"]) == {"CI", "PI"}


def test_compare_service_returns_the_plain_paths_and_the_history_monte_carlo():
    out = service.compare({"client": DATA["client"], "current_portfolio": DATA["current_portfolio"],
                           "proposed_portfolio": DATA["proposed_portfolio"], "scenarios": [BASE], "n_draws": 10})
    assert set(out) >= {"plain", "monte_carlo", "ranking", "history"} and "Base" in out["monte_carlo"]
    assert "Proposed" in out["plain"] and "early_bad_years" not in out
    assert out["monte_carlo"]["Base"]["settings"]["method"] == "history"
    with pytest.raises(ValueError):
        service.compare({"client": DATA["client"]})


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
    assert {v["verdict"] for v in out["overall"].values()} <= {"Switch", "Leans switch", "Leans keep", "Keep", "Needs cost basis"}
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
    data["client"]["current_earned_income"] = None   # no salary to take 80% of, and no withdrawal rate either
    data["client"]["withdrawal_rate_rule"] = None
    with pytest.raises(ValueError):
        convert(data)


def test_verdict_thresholds():
    from server.compare_intake import verdict
    def result(ahead, lasts, ci=0.5):
        ages = {70: {"prob_ahead_of_ci": ahead, "pi_minus_ci": {"median": 1000.0}}}
        return {"CI": {"prob_money_lasts": ci}, "options": {"A": {"ages": ages, "prob_money_lasts": lasts}}}
    assert verdict(result(0.8, 0.5), [])["A"]["verdict"] == "Switch"
    assert verdict(result(0.65, 0.5), [])["A"]["verdict"] == "Switch"
    assert verdict(result(0.6, 0.5), [])["A"]["verdict"] == "Leans switch"
    assert verdict(result(0.5, 0.5), [])["A"]["verdict"] == "Leans keep"     # half and half: no reason to pay to switch
    assert verdict(result(0.4, 0.5), [])["A"]["verdict"] == "Leans keep"
    assert verdict(result(0.8, 0.3), [])["A"]["verdict"] == "Leans keep"     # ahead but the money lasts less often
    assert verdict(result(0.35, 0.9), [])["A"]["verdict"] == "Keep"
    assert verdict(result(0.2, 0.9), [])["A"]["verdict"] == "Keep"
    held = verdict(result(0.9, 0.9), ["h1: no cost basis given, assumed equal to value"])["A"]
    assert held["verdict"] == "Needs cost basis" and any("cost basis" in r for r in held["reasons"])
    leaning = verdict(result(0.6, 0.9), ["h1: no cost basis given, assumed equal to value"])["A"]
    assert leaning["verdict"] == "Leans switch"   # only a clear Switch is held back for a missing basis


def test_overall_verdict_follows_base_when_the_scenarios_disagree():
    from server.compare_intake import overall_verdict
    assert overall_verdict({"Bear": "Keep", "Base": "Keep", "Bull": "Keep"}) == "Keep"
    assert overall_verdict({"Bear": "Keep", "Base": "Leans switch", "Bull": "Switch"}) == "Leans switch"
    assert overall_verdict({"Bear": "Keep", "Base": "Switch", "Bull": "Switch"}) == "Leans switch"   # softened
    assert overall_verdict({"Bear": "Keep", "Base": "Keep", "Bull": "Switch"}) == "Leans keep"
    assert overall_verdict({"Bear": "Keep", "Base": "Needs cost basis", "Bull": "Switch"}) == "Needs cost basis"
    assert overall_verdict({"Low": "Switch", "High": "Leans switch"}) == "Leans switch"            # no Base
    assert overall_verdict({"Low": "Keep", "High": "Leans switch"}) == "Leans keep"


def test_bad_year_chance_reaches_the_research_engine():
    base = {"asset_type": "ETF", "amount": 1000, "years": 10, "n_paths": 400}
    usual = service.project(base)["series"]["bad_years_base"]["nominal"]["p10"][-1]
    rough = service.project({**base, "bad_year_probability": 0.5, "bad_year_range": [-0.3, -0.2]})["series"]["bad_years_base"]["nominal"]["p10"][-1]
    assert rough < usual  # more and deeper bad years, a worse bad-luck outcome


def test_intake_handles_a_client_past_ninety_and_a_bad_risk_tolerance():
    from server.compare_intake import convert
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    data["client"].update(current_age=95, retirement_age=95, eval_ages=[70, 80, 90])
    client, _, _ = convert(data)
    assert client["eval_ages"] == [95]   # not [90], which the engine would refuse
    data["client"]["risk_tolerance"] = "abc"
    with pytest.raises(ValueError, match="risk_tolerance must be a number"):
        convert(data)
    data["client"]["risk_tolerance"] = 50
    assert convert(data)[0]["risk_tolerance"] == 10


def test_intake_inherits_the_account_reads_numeric_strings_and_the_purchase_date():
    from datetime import date, timedelta
    from server.compare_intake import convert
    data = json.loads((SAMPLES / "demos" / "d305_traditional_ira_roth_question.json").read_text())
    # a row that names the IRA holding it replaces but says nothing about the account stays in the IRA
    row = data["proposed_options"][0]["holdings"][0]
    row.pop("account_tax_wrapper"); row.pop("roth_conversion_bracket")
    _, _, options = convert(data)
    plan = options["Convert the IRA a bracket at a time (22%)"]
    assert any(h.get("keep") == "h1" for h in plan) and not any(h.get("funded_from") for h in plan)
    # numbers as strings (a hand-written file) are read, and a non-number is named
    data["client"]["current_age"] = "60"
    data["current_holdings"][1]["current_market_value"] = "150000"
    client, current, _ = convert(data)
    assert client["current_age"] == 60 and current[1]["value"] == 150000.0
    data["client"]["current_age"] = "sixty"
    with pytest.raises(ValueError, match="client.current_age must be a number"):
        convert(data)
    # a holding bought within the last year has a short-term gain
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    data["current_holdings"][0]["purchase_date"] = (date.today() - timedelta(days=100)).isoformat()
    _, current, _ = convert(data)
    assert current[0]["short_term_gain"] is True
    data["current_holdings"][0]["purchase_date"] = (date.today() - timedelta(days=800)).isoformat()
    assert convert(data)[1][0]["short_term_gain"] is False


def test_verdict_ignores_the_day_one_age_and_holds_back_only_when_the_option_sells_without_a_basis():
    from server.compare_intake import verdict
    ages = {60: {"prob_ahead_of_ci": 0.0, "pi_minus_ci": {"median": 0.0}},
            70: {"prob_ahead_of_ci": 0.9, "pi_minus_ci": {"median": 1000.0}},
            90: {"prob_ahead_of_ci": 0.9, "pi_minus_ci": {"median": 3000.0}}}
    result = {"CI": {"prob_money_lasts": 1.0}, "options": {"A": {"ages": ages, "prob_money_lasts": 1.0}}}
    notes = ["h1: no cost basis given, assumed equal to value (no taxable gain)"]
    old = verdict(result, notes)                        # the old behaviour: age 60 drags, any missing basis holds back
    assert old["A"]["prob_ahead"] == pytest.approx(0.6) and old["A"]["verdict"] == "Leans switch"
    new = verdict(result, notes, current_age=60, sold={"A": set()})
    assert new["A"]["prob_ahead"] == pytest.approx(0.9) and new["A"]["verdict"] == "Switch"
    held = verdict(result, notes, current_age=60, sold={"A": {"h1"}})
    assert held["A"]["verdict"] == "Needs cost basis" and "sells" in held["A"]["reasons"][-1]


def test_compare_refuses_an_option_without_holdings():
    from server.service import compare
    with pytest.raises(ValueError, match="needs a holdings list"):
        compare({"client": {"current_age": 60, "retirement_age": 65, "annual_income_need": 1000, "filing_status": "SINGLE"},
                 "current_portfolio": [{"id": "a", "asset_type": "ETF", "value": 1000}], "proposed_options": [{"name": "Empty"}],
                 "scenarios": [{"name": "Base", "rates": {"EQUITY": 0.07}}]})


def test_a_blank_spending_need_falls_back_to_80_percent_of_salary():
    from server.compare_intake import convert
    data = json.loads((SAMPLES / "demos" / "d305_traditional_ira_roth_question.json").read_text())
    data["client"]["annual_income_need"] = None            # salary 90,000 on the form
    assert convert(data)[0]["annual_income_need"] == 72000
    data["client"]["current_earned_income"] = None
    rate = data["client"].pop("withdrawal_rate_rule", None)     # the rate is the last fallback
    with pytest.raises(ValueError, match="annual_income_need is required"):
        convert(data)
    data["client"]["withdrawal_rate_rule"] = rate or 0.04
    assert convert(data)[0]["annual_income_need"] > 0


def _ira_case(income=246000, status="MFJ", age=53, options=()):
    """A taxable VTI holding and a traditional IRA; each option moves part of the VTI into an IRA."""
    return {"client": {"current_age": age, "retirement_age": 65, "annual_income_need": 90000, "filing_status": status,
                       "state_code": "VA", "current_earned_income": income, "eval_ages": [65, 70, 80, 90]},
            "current_holdings": [
                {"holding_id": "h1", "asset_class": "ETF", "ticker": "VTI", "current_market_value": 20000, "cost_basis": 15000},
                {"holding_id": "h2", "asset_class": "ETF", "ticker": "VOO", "current_market_value": 30000,
                 "account_tax_wrapper": "TRAD_IRA"}],
            "proposed_options": list(options)}


def _into(name, account, amount):
    return {"option_name": name, "holdings": [
        {"replaces": "h1", "asset_class": "ETF", "ticker": "VTI", "proposed_value": amount, "account_tax_wrapper": account},
        {"replaces": "h1", "asset_class": "ETF", "ticker": "SCHD", "proposed_value": 20000 - amount},
        {"replaces": "h2", "asset_class": "ETF", "ticker": "VOO", "proposed_value": 30000, "account_tax_wrapper": "TRAD_IRA"}]}


def test_taxable_money_into_an_ira_is_a_contribution_within_the_yearly_limit():
    from server.compare_intake import screen_payload
    refused = lambda data: screen_payload(data)[1]   # noqa: E731
    # $7,500 a year below 50, $8,600 from 50, traditional and Roth together
    assert refused(_ira_case(age=53, options=[_into("A", "TRAD_IRA", 8600)])) == {}
    assert "over the $8,600 contribution limit" in refused(_ira_case(age=53, options=[_into("A", "TRAD_IRA", 8601)]))["A"]
    assert refused(_ira_case(age=45, options=[_into("A", "TRAD_IRA", 7500)])) == {}
    assert "over the $7,500 contribution limit" in refused(_ira_case(age=45, options=[_into("A", "TRAD_IRA", 7501)]))["A"]
    both = {"option_name": "A", "holdings": [
        {"replaces": "h1", "asset_class": "ETF", "ticker": "VTI", "proposed_value": 5000, "account_tax_wrapper": "TRAD_IRA"},
        {"replaces": None, "asset_class": "ETF", "ticker": "VOO", "proposed_value": 5000, "account_tax_wrapper": "ROTH_IRA",
         "funded_from": "TAXABLE"},
        {"replaces": None, "asset_class": "ETF", "ticker": "SCHD", "proposed_value": 10000},
        {"replaces": "h2", "asset_class": "ETF", "ticker": "VOO", "proposed_value": 30000, "account_tax_wrapper": "TRAD_IRA"}]}
    assert "$10,000 put into IRAs" in refused(_ira_case(options=[both]))["A"]       # the two accounts share the limit
    assert refused(_ira_case(options=[_into("A", "TRAD_IRA", 8600)]))  == {}


def test_no_roth_contribution_at_or_above_the_income_limit():
    from server.compare_intake import screen_payload
    refused = lambda **kw: screen_payload(_ira_case(options=[_into("A", "ROTH_IRA", 5000)], **kw))[1]   # noqa: E731
    assert refused(income=251999, status="MFJ") == {}
    assert "$252,000 limit for MFJ" in refused(income=252000, status="MFJ")["A"]
    assert refused(income=167999, status="SINGLE") == {}
    assert "$168,000 limit for SINGLE" in refused(income=168000, status="SINGLE")["A"]
    assert "$168,000 limit for HOH" in refused(income=170000, status="HOH")["A"]      # head of household: the single limit
    assert refused(income=9999, status="MFS") == {}
    assert "$10,000 limit for MFS" in refused(income=10000, status="MFS")["A"]
    assert screen_payload(_ira_case(income=300000, options=[_into("A", "TRAD_IRA", 5000)]))[1] == {}   # traditional: no income limit


def test_a_refused_proposal_does_not_stop_the_others():
    data = _ira_case(options=[_into("Good", "TRAD_IRA", 5000), _into("Too much", "TRAD_IRA", 12000),
                              _into("Taxable only", "TAXABLE", 5000)])
    out = service.compare_intake({**data, "compare": {"n_draws": 8}})
    assert out["options"] == ["Good", "Taxable only"]
    assert list(out["refused"]) == ["Too much"] and out["refused"]["Too much"].startswith("Row 1: $12,000 put into IRAs")
    with pytest.raises(ValueError, match="No proposal could be compared"):
        service.compare_intake({**_ira_case(options=[_into("Too much", "TRAD_IRA", 12000)]), "compare": {"n_draws": 8}})


def test_an_annuity_with_new_contract_terms_is_an_exchange_not_the_same_contract_kept():
    """The brief's 1035 swap entered on the page: the proposed annuity row has no ticker and no transition_action, only
    new terms (3.25%, issued today, a new surrender schedule). It must be a new contract bought with the old one's
    money (surrender charge, no tax), not the old contract kept with its old rate."""
    from server.compare_intake import convert
    data = json.loads((SAMPLES / "demos" / "brief_2_3_client.json").read_text())
    for option in data["proposed_options"]:
        for row in option["holdings"]:
            row.pop("transition_action", None)       # the page's form does not carry it
    _, _, options = convert(data)
    plan = next(iter(options.values()))
    assert not any(h.get("keep") == "h2" for h in plan)
    assert any(h.get("asset_type") == "FIXED_ANNUITY" and h.get("expected_return") == 0.0325 for h in plan)
    out = service.compare_intake({**data, "compare": {"n_draws": 8}})
    base = next(b for b in out["plain"][out["options"][0]]["scenarios"] if b["name"] == "Base")
    charges = base["strategies"]["PI"]["day1_charges"]
    assert round(charges["exit_and_surrender"]) == 500 + 1350          # the fund's 1% CDSC + 1.5% x $100,000 x 0.9
    assert round(charges["tax_capital_gains_tax"]) == 7880              # the worked example's figure
    assert charges["tax_distribution_tax"] == 0                         # a 1035 exchange is not a taxable surrender
    # an annuity row with the current contract's own terms is still that contract, kept
    same = json.loads((SAMPLES / "demos" / "d302_retired_with_annuity.json").read_text())
    assert any(h.get("keep") == "h2" for h in next(iter(convert(same)[2].values())))

