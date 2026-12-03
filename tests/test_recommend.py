"""The recommender: moves it generates, the plans it builds, and the choice of the best outcome."""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "projections" / "new"))

from projection import build_portfolio  # noqa: E402
from recommend import moves as M  # noqa: E402
from recommend.select import recommend  # noqa: E402

SAMPLE = json.loads((ROOT / "projections" / "new" / "sample_input.json").read_text())
BASE = SAMPLE["scenarios"][1]


def client(need=40000):
    return {**SAMPLE["client"], "annual_income_need": need}


def test_moves_found_and_plans_are_valid():
    moves = M.generate(client(), SAMPLE["current_portfolio"])
    kinds = {m["kind"] for m in moves}
    assert {"LOW_COST", "TRIM"} <= kinds
    assert all(m["amount"] >= 1000 for m in moves if m["kind"] != "CONVERT")   # a conversion moves no money out
    for m in moves:
        plan = M.plan(SAMPLE["current_portfolio"], [m])
        positions, _ = build_portfolio(SAMPLE["current_portfolio"], plan, 50, gross=False)
        assert sum(p.value for p in positions) > 0


def test_no_moves_for_a_plain_cheap_portfolio():
    cur = [{"id": "a", "name": "SP500_INDEX", "asset_type": "ETF", "value": 60000, "expense_ratio": 0.0003, "income_yield": 0.013},
           {"id": "b", "name": "Bond fund", "asset_type": "BOND_FUND", "value": 40000, "expense_ratio": 0.0005, "income_yield": 0.04}]
    assert M.generate({"current_age": 60, "retirement_age": 65, "annual_income_need": 30000}, cur) == []


def test_second_move_on_the_same_holding_is_skipped():
    cur = SAMPLE["current_portfolio"]
    m = M.generate(client(), cur)[0]
    assert len(M.plan(cur, [m, {**m, "label": "again"}])) == len(M.plan(cur, [m]))


@pytest.mark.slow
def test_recommends_a_mix_that_beats_current_and_the_advisor():
    out = recommend(client(30000), SAMPLE["current_portfolio"], {"Advisor PI": SAMPLE["proposed_portfolio"]}, BASE,
                    draws_screen=20, draws_final=40)
    assert out["verdict"] == "Switch" and out["winner"]
    assert out["winner_detail"]["score"] > out["current"]["score"] + 3
    assert out["winner_moves"] and out["moves"]
    assert any(c["source"] == "advisor" for c in out["candidates"])
    assert all(c["eligible"] for c in out["candidates"][:1])


@pytest.mark.slow
def test_keep_when_nothing_beats_current():
    cur = [{"id": "a", "name": "SP500_INDEX", "asset_type": "ETF", "value": 600000, "expense_ratio": 0.0003, "income_yield": 0.013},
           {"id": "b", "name": "Bond fund", "asset_type": "BOND_FUND", "value": 400000, "expense_ratio": 0.0005, "income_yield": 0.04}]
    c = {"current_age": 60, "retirement_age": 65, "annual_income_need": 30000, "eval_ages": [70, 80, 90]}
    out = recommend(c, cur, {"Worse": [{"id": "n", "name": "x", "asset_type": "MUTUAL_FUND", "account": "TAXABLE", "value": 1000000,
                                        "expense_ratio": 0.02, "income_yield": 0.013, "funded_from": "TAXABLE"}]}, BASE,
                    draws_screen=20, draws_final=40)
    assert out["verdict"] == "Keep" and out["winner"] is None


@pytest.mark.slow
def test_candidate_that_makes_money_fail_more_often_is_not_chosen():
    out = recommend(client(80000), SAMPLE["current_portfolio"], {"Advisor PI": SAMPLE["proposed_portfolio"]}, BASE,
                    draws_screen=20, draws_final=40)
    advisor = next(c for c in out["candidates"] if c["name"] == "Advisor PI")
    assert advisor["after_tax_gain"] < 0 and out["winner"] != "Advisor PI"   # dearer and worse off: never the pick


@pytest.mark.slow
def test_works_without_advisor_options_and_does_not_mutate_input():
    cur = copy.deepcopy(SAMPLE["current_portfolio"])
    out = recommend(client(30000), cur, {}, BASE, draws_screen=20, draws_final=40)
    assert out["verdict"] in ("Switch", "Keep")
    assert cur == SAMPLE["current_portfolio"]


# --- the intake-format winner, its backtest, and the route
SAMPLES = ROOT / "data" / "sample_inputs"
DEMOS = SAMPLES / "demos"


def expensive_fund_client():
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    data["current_holdings"][0].update(asset_class="MUTUAL_FUND", expense_ratio=0.0125, ticker="VFIAX",
                                       cost_basis=100000, exit_surrender_pct=0, current_market_value=100000)
    data["client"]["annual_income_need"] = 30000
    data["proposed_options"] = []
    data["recommend"] = {"draws_screen": 20, "draws_final": 40}
    return data


@pytest.mark.slow
def test_winner_comes_back_as_an_intake_option_and_is_backtested():
    from recommend.api import recommend_intake
    from server import compare_intake as intake
    data = expensive_fund_client()
    out = recommend_intake(data)
    assert out["verdict"] == "Switch" and out["winner_option"]["option_name"].startswith("Recommended portfolio")
    rows = out["winner_option"]["holdings"]
    assert rows[0]["replaces"] == "h1" and rows[0]["asset_class"] == "SP500_INDEX" and rows[0]["proposed_value"] == 100000
    assert rows[0]["transition_action"] == "LIQUIDATE_AND_REBUY" and rows[1]["replaces"] == "h2"
    assert out["backtest"]["status"] == "ok" and out["backtest"]["decisions"]
    # the option can be pasted back into the form: it converts, and scores close to what the recommender scored
    again = {k: v for k, v in data.items() if k != "recommend"}
    again["proposed_options"] = [out["winner_option"]]
    c, cur, options = intake.convert(again)
    from scoring.portfolio import score_portfolios
    from server.service import history_model
    base = intake.DEFAULT_SCENARIOS[1]
    pasted = score_portfolios(c, cur, options, base, n_draws=40, seed=8,
                              sampler=history_model(cur, options.values(), [base]).sampler(base))   # the same paths as the recommender
    assert abs(next(iter(pasted["options"].values()))["score"] - out["winner_detail"]["score"]) < 6


def test_partial_move_keeps_the_rest_and_buys_with_no_replaced_holding():
    from recommend.intake_format import option_from_moves
    data = expensive_fund_client()
    move = {"holding": "h2", "amount": 50000.0,
            "new": {"name": "Low-cost bond fund", "expense_ratio": 0.0005, "advisory_fee": 0.0003, "account": "TAXABLE",
                    "funded_from": "TAXABLE"}}
    rows = option_from_moves(data, [move], "x")["holdings"]
    assert [r["replaces"] for r in rows] == ["h1", "h2", None]
    assert rows[1]["proposed_value"] == 150000 and rows[2]["asset_class"] == "BOND_FUND" and rows[2]["proposed_value"] == 50000


@pytest.mark.slow
def test_advisor_winner_is_passed_through_unchanged():
    from recommend.api import recommend_intake
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    data["recommend"] = {"draws_screen": 20, "draws_final": 40}
    out = recommend_intake(data)
    if out["winner"] and out["winner_is_advisor_option"]:
        assert out["winner_option"] in data["proposed_options"]
    assert out["verdict"] in ("Switch", "Keep") and "backtest" in out and "winner_option" in out


@pytest.mark.slow
def test_keep_says_why_when_moves_exist_but_none_help():
    from recommend.api import recommend_intake
    data = expensive_fund_client()
    data["current_holdings"][0].update(cost_basis=1000, exit_surrender_pct=0.08, expense_ratio=0.0045)  # big tax and exit charge, small saving
    out = recommend_intake(data)
    assert out["verdict"] == "Keep" and out["winner_option"] is None and out["backtest"] is None
    assert out["candidates"] and any(why in out["reasons"][0] for why in ("stays", "less often", "points from"))  # it says why


def test_route_is_registered():
    from server.app import ROUTES
    assert "/api/recommend_intake" in ROUTES


# --- the one lead verdict
def lead_for(data):
    from recommend.api import recommend_intake
    data["recommend"] = {"draws_screen": 20, "draws_final": 40}
    return recommend_intake(data)


@pytest.mark.slow
def demo(name, fee=None):
    data = json.loads((SAMPLES / "demos" / f"{name}.json").read_text(encoding="utf-8"))
    if fee is not None:  # a dearer advisory fee on the first holding, so cutting it is worth clearly more
        data["current_holdings"][0]["advisory_fee"] = fee
    return data


@pytest.mark.slow
def test_switch_with_every_check_agreeing_is_high_confidence():
    lead = lead_for(demo("d301_funded_pre_retiree", fee=0.015))["lead"]
    assert lead["headline"].startswith("Switch to: ") and lead["verdict"] == "Switch" and lead["confidence"] == "High"
    assert [c["name"] for c in lead["checks"]] == ["Score", "Projection", "Backtest"]
    assert all(c["status"] == "supports" for c in lead["checks"])


@pytest.mark.slow
def test_a_backtest_check_that_disagrees_lowers_confidence_but_not_the_headline():
    out = lead_for(expensive_fund_client())
    lead = out["lead"]
    history = next(c for c in lead["checks"] if c["name"] == "Backtest")
    assert history["status"] == "against" and lead["confidence"] == "Medium"
    assert lead["verdict"] == out["verdict"] == "Switch" and "But backtest disagrees" in lead["reason"]


@pytest.mark.slow
def test_a_fee_cut_worth_real_money_is_a_switch_and_the_verdict_leads_with_the_dollars():
    out = lead_for(demo("d301_funded_pre_retiree"))                 # a 1% fee cut on a funded client
    lead = out["lead"]
    assert lead["headline"].startswith("Switch to: Negotiate") and lead["verdict"] == "Switch"
    assert out["winner_detail"]["why"]["total"] > 100000              # it leaves far more after-tax money at the last age
    assert lead["checks"][0]["detail"].startswith("Leaves +")         # and the Score check says so in dollars first


def test_keep_when_the_change_scores_higher_but_leaves_less_money(monkeypatch):
    from recommend import select
    entry = {"prob_money_lasts": 1.0, "score": 70.0, "batches_better_than_current": 5, "batches": 5,
             "p10_after_tax_wealth": 1.0, "why": {"total": -5000.0, "bad_run_total_10th_percentile": -9000.0}}
    ci = {"prob_money_lasts": 1.0, "score": 60.0, "median_after_tax_wealth": 1000000.0}
    monkeypatch.setattr(select.M, "generate", lambda client, current: [])
    monkeypatch.setattr(select, "_score", lambda *a, **k: {"current": ci, "options": {"X": entry}, "draws": 5})
    out = select.recommend({}, [], {"X": []}, {})
    assert out["verdict"] == "Keep" and "under the 10,000 needed" in out["reasons"][0]   # +10 points, but less money
    entry["why"]["total"] = 5000.0                                                        # more, but under 1% of $1M
    assert select.recommend({}, [], {"X": []}, {})["verdict"] == "Keep"
    entry["why"]["total"] = 15000.0
    assert select.recommend({}, [], {"X": []}, {})["verdict"] == "Switch"


@pytest.mark.slow
def test_underfunded_clients_still_get_a_verdict_with_distinct_scores():
    lead = lead_for(demo("d304_underfunded_on_purpose", fee=0.015))["lead"]
    assert lead["verdict"] == "Switch"
    detail = lead["checks"][0]["detail"]
    assert "Scores" in detail and "against" in detail and "41.4 against 41.4" not in detail  # the scores differ: no cliff at 40


def test_confidence_rules():
    from recommend.verdict import lead_verdict
    rec = {"verdict": "Keep", "candidates": [], "rule": {"min_points_gain": 3}, "winner": None}
    no = lambda name: {"overall": {"A": {"verdict": name}}, "options": ["A"]}  # noqa: E731
    assert lead_verdict(rec, None, None)["confidence"] == "High"                 # nothing disagrees
    assert lead_verdict(rec, no("Switch"), None)["confidence"] == "Medium"       # the advisor's option looks ahead
    switching = {"verdict": "Switch", "winner": "X", "winner_detail": {"score": 70, "prob_money_lasts": 1.0, "why": {"total": 1000.0}},
                 "current": {"score": 60, "prob_money_lasts": 1.0}, "candidates": []}
    bad_history = {"status": "ok", "decisions": [{"transition_action": "REBALANCE", "approve_sleeve": False, "reason": "drawdown_limit"}]}
    assert lead_verdict(switching, no("Keep"), bad_history)["confidence"] == "Low"   # two checks disagree
    assert lead_verdict(switching, no("Keep"), None)["confidence"] == "Medium"       # one disagrees, one unavailable


def test_kept_rows_of_a_generated_option_keep_their_account_and_terms():
    """A kept holding in the option must read back as the same holding: an IRA stays an IRA (not a taxable sale
    funded from the IRA) and an annuity keeps its contract terms."""
    from recommend.intake_format import option_from_moves
    from server import compare_intake as intake
    move = {"holding": "h2", "kind": "REBALANCE", "amount": 1000.0,
            "new": {"name": "SP500_INDEX", "expense_ratio": 0.0003, "advisory_fee": 0.0, "account": "TAXABLE", "funded_from": "TAXABLE"}}
    ira = json.loads((DEMOS / "d305_traditional_ira_roth_question.json").read_text())
    option = option_from_moves(ira, [move], "x")
    kept = next(r for r in option["holdings"] if r["replaces"] == "h1")
    assert kept["account_tax_wrapper"] == "TRAD_IRA" and kept["expense_ratio"] == 0.0003
    _, _, options = intake.convert({**ira, "proposed_options": [option]})
    assert any(h.get("keep") == "h1" for h in options["x"]) and not any(h.get("funded_from") == "TRAD_IRA" for h in options["x"])
    annuity = json.loads((DEMOS / "d302_retired_with_annuity.json").read_text())
    move["holding"] = "h3"
    _, _, options = intake.convert({**annuity, "proposed_options": [option_from_moves(annuity, [move], "y")]})
    assert any(h.get("keep") == "h2" for h in options["y"])   # the annuity converts, terms intact


def test_no_proposal_gets_a_suggested_option_the_page_can_compare():
    from recommend.api import recommend_intake
    data = json.loads((DEMOS / "d305_traditional_ira_roth_question.json").read_text())
    data["proposed_options"] = []
    out = recommend_intake({**data, "compare": {"n_draws": 20}, "recommend": {"draws_screen": 8, "draws_final": 12}})
    option = out["suggested_option"]
    assert option is not None and option["holdings"] and option["option_name"]
    assert out["suggested_is_recommended"] == (out["winner"] is not None)
    if out["winner"]:
        assert option == out["winner_option"]
    else:
        assert option["option_name"].startswith("Suggested (not recommended)")
    # a client the move rules have nothing for: no suggestion, and no error
    plain = json.loads((DEMOS / "d304_underfunded_on_purpose.json").read_text())
    plain["proposed_options"] = []
    out = recommend_intake({**plain, "compare": {"n_draws": 20}, "recommend": {"draws_screen": 8, "draws_final": 12}})
    assert out["suggested_option"] is None and out["candidates"] == []
    # with a proposal given, nothing is suggested
    data = json.loads((DEMOS / "d305_traditional_ira_roth_question.json").read_text())
    out = recommend_intake({**data, "compare": {"n_draws": 20}, "recommend": {"draws_screen": 8, "draws_final": 12}})
    assert out["suggested_option"] is None


def test_when_nothing_helps_the_candidates_are_sorted_best_first(monkeypatch):
    from recommend import select
    from server import compare_intake as intake
    data = json.loads((DEMOS / "d305_traditional_ira_roth_question.json").read_text())
    client, current, _ = intake.convert(data)

    def fake_score(client, current, options, scenario, draws, seed, sampler=None):
        entry = lambda score: {"score": score, "prob_money_lasts": 1.0, "batches_better_than_current": 0, "batches": 5,  # noqa: E731
                               "median_after_tax_wealth": 1.0, "p10_after_tax_wealth": 0.0,
                               "why": {"total": -1.0, "bad_run_total_10th_percentile": -1.0}}
        return {"current": entry(60.0), "options": {name: entry(60.0 - 5 + i) for i, name in enumerate(options)}, "draws": draws}
    monkeypatch.setattr(select, "_score", fake_score)
    out = select.recommend(client, current, {}, {"name": "Base", "rates": {}})
    scores = [c["score"] for c in out["candidates"]]
    assert out["winner"] is None and scores == sorted(scores, reverse=True) and len(scores) > 1
    assert next(iter(out["_candidate_moves"])) and out["candidates"][0]["name"] in out["_candidate_moves"]
