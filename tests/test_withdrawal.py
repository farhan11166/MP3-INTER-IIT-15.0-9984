"""Will the money last: the sustainable spending level, the withdrawal rate it means, and why the money runs out."""
import json
import sys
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
    assert len(out["portfolios"]) == 1 + len(json.loads((DEMOS / "d301_funded_pre_retiree.json").read_text())["proposed_options"])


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
    assert "Not a sequence-risk story" in text and "Sequence risk:" not in text and "-10,000)" in text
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
