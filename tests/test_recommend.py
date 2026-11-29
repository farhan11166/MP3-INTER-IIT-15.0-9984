"""The recommender: moves it generates, the plans it builds, and the choice of the best outcome."""
import copy
import json
import sys
from pathlib import Path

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
    assert all(m["amount"] >= 1000 for m in moves)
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


def test_recommends_a_mix_that_beats_current_and_the_advisor():
    out = recommend(client(30000), SAMPLE["current_portfolio"], {"Advisor PI": SAMPLE["proposed_portfolio"]}, BASE,
                    draws_screen=20, draws_final=40)
    assert out["verdict"] == "Switch" and out["winner"]
    assert out["winner_detail"]["score"] > out["current"]["score"] + 3
    assert out["winner_moves"] and out["moves"]
    assert any(c["source"] == "advisor" for c in out["candidates"])
    assert all(c["eligible"] for c in out["candidates"][:1])


def test_keep_when_nothing_beats_current():
    cur = [{"id": "a", "name": "SP500_INDEX", "asset_type": "ETF", "value": 600000, "expense_ratio": 0.0003, "income_yield": 0.013},
           {"id": "b", "name": "Bond fund", "asset_type": "BOND_FUND", "value": 400000, "expense_ratio": 0.0005, "income_yield": 0.04}]
    c = {"current_age": 60, "retirement_age": 65, "annual_income_need": 30000, "eval_ages": [70, 80, 90]}
    out = recommend(c, cur, {"Worse": [{"id": "n", "name": "x", "asset_type": "MUTUAL_FUND", "account": "TAXABLE", "value": 1000000,
                                        "expense_ratio": 0.02, "income_yield": 0.013, "funded_from": "TAXABLE"}]}, BASE,
                    draws_screen=20, draws_final=40)
    assert out["verdict"] == "Keep" and out["winner"] is None


def test_candidate_that_makes_money_fail_more_often_is_not_chosen():
    out = recommend(client(80000), SAMPLE["current_portfolio"], {"Advisor PI": SAMPLE["proposed_portfolio"]}, BASE,
                    draws_screen=20, draws_final=40)
    advisor = next(c for c in out["candidates"] if c["name"] == "Advisor PI")
    assert not advisor["eligible"] and out["winner"] != "Advisor PI"


def test_works_without_advisor_options_and_does_not_mutate_input():
    cur = copy.deepcopy(SAMPLE["current_portfolio"])
    out = recommend(client(30000), cur, {}, BASE, draws_screen=20, draws_final=40)
    assert out["verdict"] in ("Switch", "Keep")
    assert cur == SAMPLE["current_portfolio"]


# --- the intake-format winner, its backtest, and the route
SAMPLES = ROOT / "data" / "sample_inputs"


def expensive_fund_client():
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    data["current_holdings"][0].update(asset_class="MUTUAL_FUND", expense_ratio=0.0125, ticker="VFIAX",
                                       cost_basis=100000, exit_surrender_pct=0, current_market_value=100000)
    data["client"]["annual_income_need"] = 30000
    data["proposed_options"] = []
    data["recommend"] = {"draws_screen": 20, "draws_final": 40}
    return data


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
    pasted = score_portfolios(c, cur, options, intake.DEFAULT_SCENARIOS[1], n_draws=40, seed=8)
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


def test_advisor_winner_is_passed_through_unchanged():
    from recommend.api import recommend_intake
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text())
    data["recommend"] = {"draws_screen": 20, "draws_final": 40}
    out = recommend_intake(data)
    if out["winner"] and out["winner_is_advisor_option"]:
        assert out["winner_option"] in data["proposed_options"]
    assert out["verdict"] in ("Switch", "Keep") and "backtest" in out and "winner_option" in out


def test_keep_says_why_when_moves_exist_but_none_help():
    from recommend.api import recommend_intake
    data = expensive_fund_client()
    data["current_holdings"][0].update(cost_basis=1000, exit_surrender_pct=0.05)  # big tax and exit charge
    out = recommend_intake(data)
    assert out["verdict"] == "Keep" and out["winner_option"] is None and out["backtest"] is None
    assert out["candidates"] and "stays" in out["reasons"][0]


def test_route_is_registered():
    from server.app import ROUTES
    assert "/api/recommend_intake" in ROUTES
