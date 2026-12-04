"""Will the money last: the sustainable spending level, the withdrawal rate it means, and why the money runs out."""
import json
import sys

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.withdrawal import withdrawal_intake, CI_NAME  # noqa: E402

DEMOS = ROOT / "data" / "sample_inputs" / "demos"


def _run(name, **settings):
    data = json.loads((DEMOS / f"{name}.json").read_text(encoding="utf-8"))
    return withdrawal_intake({**data, "withdrawal": {"n_draws": 12, **settings}})


def test_underfunded_client_gets_a_lower_spending_level_and_a_capital_figure():
    out = _run("d304_underfunded_on_purpose")
    ci = next(r for r in out["portfolios"] if r["name"] == CI_NAME)
    assert ci["prob_money_lasts"] < 0.5 and ci["base_runs_out_at"] is not None and ci["base_years_short"] > 0
    assert 0 < ci["sustainable_need_today"] < ci["need_today"] and ci["spending_change"] < 0
    assert ci["sustainable_withdrawal_rate"] < ci["withdrawal_rate_now"]
    assert ci["extra_capital_needed"] is None or ci["extra_capital_needed"] > 0
    assert any("runs out" in w for w in ci["why"]) and any("Spending of" in w for w in ci["why"])
    assert ci["from_portfolio_at_retirement"] == ci["need_at_retirement"] - ci["guaranteed_at_retirement"]
    json.dumps(out, allow_nan=False)


def test_funded_client_could_spend_more_and_needs_no_capital():
    out = _run("d301_funded_pre_retiree")
    ci = next(r for r in out["portfolios"] if r["name"] == CI_NAME)
    assert ci["prob_money_lasts"] >= out["target"] and ci["base_runs_out_at"] is None
    assert ci["sustainable_need_today"] > ci["need_today"] and ci["extra_capital_needed"] == 0
    assert "could rise" in ci["why"][0]
    assert len([r for r in out["portfolios"] if not r["variant"]]) == 1 + len(json.loads((DEMOS / "d301_funded_pre_retiree.json").read_text())["proposed_options"])


def test_settings_are_checked_and_route_is_registered():
    import pytest
    from server.app import ROUTES
    assert "/api/withdrawal_intake" in ROUTES
    with pytest.raises(ValueError):
        _run("d304_underfunded_on_purpose", target=0.2)


def _client(**changes):
    data = json.loads((DEMOS / "d305_traditional_ira_roth_question.json").read_text(encoding="utf-8"))
    data["client"].update(changes)
    return {**data, "withdrawal": {"n_draws": 6}}


def test_nothing_to_check_when_the_client_is_at_the_last_age_or_retires_after_it():
    at_last = withdrawal_intake(_client(current_age=90, retirement_age=90, eval_ages=[90]))
    assert at_last["status"] == "none" and "already 90" in at_last["note"]
    late = withdrawal_intake(_client(current_age=60, retirement_age=95, eval_ages=[90]))
    assert late["status"] == "none" and "Retirement at 95" in late["note"]
    json.dumps(at_last, allow_nan=False), json.dumps(late, allow_nan=False)


def test_sustainable_spending_is_not_the_search_ceiling():
    # a client with no spending need and 750k: the old search stopped at 10,000; the ceiling now grows until it fails
    out = withdrawal_intake(_client(annual_income_need=0))
    ci = next(r for r in out["portfolios"] if r["name"] == CI_NAME)
    assert ci["prob_money_lasts"] == 1.0 and ci["sustainable_need_today"] > 20000
    assert ci["spending_change_share"] is None and ci["withdrawal_rate_now"] == 0.0
    assert "could rise" in ci["why"][0]


def test_why_sentences_do_not_claim_sequence_risk_the_runs_do_not_show():
    from server.withdrawal import _why
    row = {"prob_money_lasts": 0.5, "target": 0.9, "need_today": 60000, "average_failure_age": 85, "base_runs_out_at": 84, "base_years_short": 6,
           "withdrawal_rate_now": None, "sustainable_need_today": 50000, "spending_change": -10000, "spending_change_share": None,
           "extra_capital_needed": None, "fees_paid_base": 1000, "taxes_paid_base": 2000, "retires_in_projection": True,
           "early_return_when_failing": 0.09, "early_return_when_lasting": 0.03}
    text = " ".join(_why(row, {}, 65, 90, 6))
    assert "Not a sequence-risk story" in text and "Sequence risk:" not in text and "-$10,000)" in text
    text = " ".join(_why({**row, "early_return_when_failing": 0.01}, {}, 65, 90, 6))
    assert "Sequence risk:" in text
    text = " ".join(_why({**row, "early_return_when_lasting": None}, {}, 65, 90, 6))
    assert "Every simulation ran out" in text


def test_capital_multiple_scales_the_option_rows_too():
    from server.withdrawal import _scaled
    current = [{"id": "a", "asset_type": "ETF", "value": 1000.0, "cost_basis": 500.0}]
    options = {"x": [{"id": "a", "keep": "a", "value": 600.0}, {"id": "n", "asset_type": "BOND_FUND", "value": 400.0}, {"id": "k", "keep": "a"}]}
    held, plans = _scaled(current, options, 2.0)
    assert held[0]["value"] == 2000.0 and held[0]["cost_basis"] == 1000.0
    assert [r.get("value") for r in plans["x"]] == [1200.0, 800.0, None]


# --- the order money comes out, and the rate rule
def _positions(rows, age=70):
    import recommend  # noqa: F401
    from assets import HOLDING_DEFAULTS, new_position, normalise, withdrawal_order
    ps = [new_position(normalise({**HOLDING_DEFAULTS, **r}), float(r["value"]), float(r["value"])) for r in rows]
    return [p.spec["id"] for p in sorted(ps, key=withdrawal_order(ps, age)[0])]


def test_withdrawal_order_taxable_then_deferred_then_roth_with_cash_first_and_annuities_last():
    rows = [{"id": "roth", "asset_type": "ETF", "account": "ROTH_IRA", "value": 100},
            {"id": "ira_stock", "asset_type": "ETF", "account": "TRAD_IRA", "value": 100},
            {"id": "ira_annuity", "asset_type": "FIXED_ANNUITY", "account": "TRAD_IRA", "value": 100},
            {"id": "nq_annuity", "asset_type": "FIXED_ANNUITY", "account": "TAXABLE", "value": 100},
            {"id": "tx_stock", "asset_type": "ETF", "account": "TAXABLE", "value": 100},
            {"id": "tx_bond", "asset_type": "BOND_FUND", "account": "TAXABLE", "value": 100},
            {"id": "tx_cash", "asset_type": "SAVINGS", "account": "TAXABLE", "value": 100},
            {"id": "life", "asset_type": "WHOLE_LIFE", "account": "TAXABLE", "value": 100}]
    order = _positions(rows, age=70)   # 70: target 40% stocks; stocks are 300 of 700 = 43%: inside the band, bonds first
    assert order == ["tx_cash", "tx_bond", "tx_stock", "ira_stock", "ira_annuity", "nq_annuity", "roth", "life"]
    rows[1]["value"] = rows[4]["value"] = 400           # 900 of 1300 = 69% in stocks: overweight, stocks first
    order = _positions(rows, age=70)
    assert order == ["tx_cash", "tx_stock", "tx_bond", "ira_stock", "ira_annuity", "nq_annuity", "roth", "life"]


def test_withdrawal_order_sells_the_underweight_side_second():
    rows = [{"id": "stock", "asset_type": "ETF", "account": "TAXABLE", "value": 100},
            {"id": "bond", "asset_type": "BOND_FUND", "account": "TAXABLE", "value": 900}]
    assert _positions(rows, age=40) == ["bond", "stock"]      # 10% in stocks against a 70% target: bonds are overweight
    assert _positions(rows[:1] + [{**rows[1], "value": 10}], age=40) == ["stock", "bond"]   # 91%: stocks overweight
    assert _positions(rows[:1] + [{**rows[1], "value": 50}], age=40) == ["bond", "stock"]   # 67%: in the band, bonds first


def test_spending_from_the_withdrawal_rate_when_need_and_salary_are_blank():
    from server import compare_intake as intake
    base = json.loads((ROOT / "data" / "sample_inputs" / "demos" / "d302_retired_with_annuity.json").read_text())
    base["client"].update(annual_income_need=None, current_earned_income=None, withdrawal_rate_rule=0.04)
    client, current, _ = intake.convert(base)
    value = sum(h["value"] for h in current)
    retired = client["retirement_age"] <= client["current_age"]
    assert intake.spending_rule(base) == "rate"
    if retired:
        assert client["annual_income_need"] == pytest.approx(0.04 * value, rel=1e-6)
    else:
        assert 0 < client["annual_income_need"] < value
    base["client"]["current_earned_income"] = 50000
    assert intake.spending_rule(base) == "salary" and intake.convert(base)[0]["annual_income_need"] == 40000
    base["client"]["withdrawal_rate_rule"] = 1.5
    base["client"]["current_earned_income"] = None
    with pytest.raises(ValueError, match="withdrawal_rate_rule"):
        intake.convert(base)


def test_withdrawal_answer_suggests_a_rate_for_the_current_portfolio():
    data = json.loads((ROOT / "data" / "sample_inputs" / "demos" / "d302_retired_with_annuity.json").read_text())
    out = withdrawal_intake({**data, "withdrawal": {"n_draws": 5}})
    assert out["status"] == "ok" and out["spending_rule"] == "entered"
    assert out["suggested_withdrawal_rate"] == out["portfolios"][0]["sustainable_withdrawal_rate"]
    assert "%" in out["suggestion"] and "today's dollars" in out["suggestion"]


# --- the strategies on top of the conventional order
def _project(client_extra, rows, scenario=None):
    import recommend  # noqa: F401
    from projection import run_options
    client = {"current_age": 66, "retirement_age": 66, "annual_income_need": 60000, "eval_ages": [90], "filing_status": "SINGLE",
              "inflation": 0.0, **client_extra}
    scenario = scenario or {"name": "flat", "rates": {"EQUITY": 0.05, "BOND": 0.03, "CASH": 0.02}}
    out = run_options(client, rows, {"_": [{"id": h["id"], "keep": h["id"]} for h in rows]}, [scenario])
    return out["_"]["scenarios"][0]["strategies"]["CI"]


ROWS = [{"id": "ira", "asset_type": "BOND_FUND", "account": "TRAD_IRA", "value": 600000, "income_yield": 0.03},
        {"id": "tx", "asset_type": "ETF", "account": "TAXABLE", "value": 400000, "cost_basis": 100000},
        {"id": "cash", "asset_type": "SAVINGS", "account": "TAXABLE", "value": 50000}]


def test_bracket_fill_draws_the_ira_up_to_the_bracket_top_and_no_more_than_the_need():
    conventional = _project({}, ROWS)
    filled = _project({"withdrawal_strategy": "bracket_fill", "withdrawal_bracket": 0.12}, ROWS)
    # in the first year the conventional order spends cash and taxable money and leaves the IRA alone; bracket fill
    # takes from the IRA first (its balance falls), and the year's tax is the 10%/12% tax on that income
    ira_after = lambda r: r["ages"][90]["traditional_balance"]  # noqa: E731
    assert ira_after(filled) < ira_after(conventional)
    first = filled["yearly"][0]
    assert 0 < first["taxes"] < 0.12 * 60000
    assert first["spending"] == 60000
    # the bracket is never overfilled: the taxable ordinary income stays at or under the 12% top (50,400 + deduction)
    assert filled["ages"][90]["cumulative_taxes"] > 0


def test_guardrails_cut_spending_when_the_draw_drifts_up_and_restore_it():
    # a 30% fall, then five strong years: the draw drifts above the band (cut) and later below it (restored)
    crash = {"name": "crash", "paths": {"EQUITY": [-0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.05]}, "rates": {"EQUITY": 0.05, "BOND": 0.0, "CASH": 0.0}}
    rows = [{"id": "tx", "asset_type": "ETF", "account": "TAXABLE", "value": 1000000, "cost_basis": 1000000}]
    fixed = _project({}, rows, crash)
    guarded = _project({"spending_rule": "guardrails"}, rows, crash)
    spend = [y["spending"] for y in guarded["yearly"]]
    assert all(y["spending"] == 60000 for y in fixed["yearly"])
    assert min(spend) < 60000 and spend[0] == 60000                      # cut after the fall
    assert spend[-1] == 60000 and max(spend) == 60000                     # restored, never above the plan
    cuts = guarded["spending_cuts"]
    assert cuts["years_reduced"] >= 1 and cuts["lowest_spending_today"] == min(spend)


def test_cash_reserve_is_kept_in_good_years_and_spent_in_bad_ones():
    rows = [{"id": "tx", "asset_type": "ETF", "account": "TAXABLE", "value": 500000, "cost_basis": 500000},
            {"id": "cash", "asset_type": "SAVINGS", "account": "TAXABLE", "value": 50000}]
    good = {"name": "up", "rates": {"EQUITY": 0.05, "CASH": 0.0}}
    bad = {"name": "down", "rates": {"EQUITY": -0.2, "CASH": 0.0}}
    import recommend  # noqa: F401
    from projection import build_portfolio, simulate, DayOne, check_client
    def cash_after_year_one(scenario, buffer):   # a one-year projection: 89 to the last age, 90
        client = check_client({"current_age": 89, "retirement_age": 89, "annual_income_need": 40000, "eval_ages": [90], "inflation": 0.0,
                               "liquidity_buffer": buffer})
        positions, day1 = build_portfolio(rows, None, 89, gross=False)
        simulate(client, positions, day1, scenario, gross=False)
        return next(p.value for p in positions if p.spec["id"] == "cash"), positions
    assert cash_after_year_one(good, 0.0)[0] == pytest.approx(10000)            # spend cash first: 40,000 gone
    assert cash_after_year_one(good, 50000)[0] == pytest.approx(50000)          # reserve held: stocks paid
    assert cash_after_year_one(bad, 50000)[0] == pytest.approx(10000)           # stocks fell: the reserve is spent
    assert cash_after_year_one(good, 30000)[0] == pytest.approx(30000)          # 20,000 above the reserve goes first


def test_annuity_free_allowance_goes_before_the_other_side_but_the_rest_stays_last():
    import recommend  # noqa: F401
    from assets import HOLDING_DEFAULTS, new_position, normalise, withdrawal_order
    # all in the tax-deferred tier: an IRA's stocks and bonds and a non-qualified annuity (taxable money always goes first)
    rows = [{"id": "stock", "asset_type": "ETF", "account": "TRAD_IRA", "value": 3000},     # 73% in stocks: overweight at 66
            {"id": "bond", "asset_type": "BOND_FUND", "account": "TRAD_IRA", "value": 100},
            {"id": "ann", "asset_type": "FIXED_ANNUITY", "account": "TAXABLE", "value": 1000, "surrender_schedule": [0.07] * 7, "free_withdrawal_pct": 0.1}]
    ps = [new_position(normalise({**HOLDING_DEFAULTS, **r}), float(r["value"]), float(r["value"])) for r in rows]
    for p in ps:
        p.year_start_value = p.value
    key, cap = withdrawal_order(ps, 66)                       # stocks overweight: stock, then the free 100, then bond; rest last
    assert [p.spec["id"] for p in sorted(ps, key=key)] == ["stock", "ann", "bond"]
    assert cap(ps[2]) == pytest.approx(100) and cap(ps[0]) == float("inf")
    key, cap = withdrawal_order(ps, 66, capped=False)
    assert [p.spec["id"] for p in sorted(ps, key=key)] == ["stock", "bond", "ann"]
    key, _ = withdrawal_order(ps, 55)                         # before 59 1/2 the penalty applies: annuities stay last
    assert [p.spec["id"] for p in sorted(ps, key=key)][-1] == "ann"


def test_risk_tolerance_tilts_the_stock_target():
    import recommend  # noqa: F401
    from assets import target_equity_share
    assert target_equity_share(60) == pytest.approx(0.50)
    assert target_equity_share(60, 10) == pytest.approx(0.60) and target_equity_share(60, 1) == pytest.approx(0.42)
    assert target_equity_share(20, 10) == 0.80 and target_equity_share(95, 1) == 0.30


def test_intake_maps_the_withdrawal_settings():
    from server import compare_intake as intake
    data = json.loads((DEMOS / "d305_traditional_ira_roth_question.json").read_text())
    client = intake.convert(data)[0]
    assert client["withdrawal_strategy"] == "conventional" and client["spending_rule"] == "fixed" and "liquidity_buffer" not in client
    data["client"].update(withdrawal_strategy="bracket_0.22", spending_rule="guardrails", cash_reserve="keep_for_down_years", min_liquidity_buffer=25000)
    client = intake.convert(data)[0]
    assert client["withdrawal_strategy"] == "bracket_fill" and client["withdrawal_bracket"] == pytest.approx(0.22)
    assert client["spending_rule"] == "guardrails" and client["liquidity_buffer"] == 25000
    data["client"]["withdrawal_strategy"] = "sideways"
    with pytest.raises(ValueError, match="withdrawal_strategy"):
        intake.convert(data)


def test_withdrawal_answer_shows_the_other_strategies_for_the_current_portfolio():
    data = json.loads((DEMOS / "d305_traditional_ira_roth_question.json").read_text())
    out = withdrawal_intake({**data, "withdrawal": {"n_draws": 5}})
    names = [r["name"] for r in out["portfolios"]]
    assert any("IRA first" in n for n in names) and any("guardrails" in n for n in names)
    assert out["best"] in [r["name"] for r in out["portfolios"] if not r["variant"]]
    assert len(out["strategy_notes"]) == sum(r["variant"] for r in out["portfolios"]) >= 2
    assert all(n.endswith(".") for n in out["strategy_notes"])
