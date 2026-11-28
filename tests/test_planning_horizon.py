"""A switch must pay its cost back before the planning age (default 90), not before retirement.

The old deadline was retirement_age - current_age, which is 0 for a client who is already retired, so no switch with
any cost could ever be approved for a retiree."""
import json
from pathlib import Path

import pytest

from backtest.engine import DEFAULT_PLANNING_AGE
from server import service

ROOT = Path(__file__).resolve().parent.parent
HIDDEN = {"ticker": None, "industry": None, "stock_size": None, "confirmed_us_common_stock": None}


def decide(age, retirement_age=65, *, options=None, client=None, cost_basis=190000, fee_to=0.0025):
    """The decision for one sleeve: the fee falls from 1.5% to `fee_to` on a $200,000 S&P 500 holding (with a small
    cost: tax on the gain above its cost basis)."""
    data = json.loads((ROOT / "data" / "sample_inputs" / "p102_mid_career.json").read_text())
    data["client"] = {**data["client"], "persona_id": "R", "current_age": age, "retirement_age": retirement_age,
                      "eval_ages": [a for a in (60, 70, 80, 90) if a >= age] or [90], **(client or {})}
    data["current_holdings"] = [{**HIDDEN, "asset_class": "SP500_INDEX", "ticker": "SP500", "holding_id": "h1",
                                 "current_market_value": 200000, "advisory_fee": 0.015, "cost_basis": cost_basis}]
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "Lower the fee", "holdings": [
        {**HIDDEN, "replaces": "h1", "asset_class": "SP500_INDEX", "ticker": "SP500", "proposed_value": 200000,
         "advisory_fee": fee_to, "transition_action": "LIQUIDATE_AND_REBUY"}]}]
    data["options"] = {"start": "2015-12-31", "end": "2025-12-31", **(options or {})}
    out = service.analyze(data)
    return out["decisions"][0], out


def test_a_retiree_can_approve_a_switch_that_pays_for_itself():
    for age in (65, 72):
        decision, _ = decide(age, 65)  # already retired: the old deadline was 0 years
        assert decision["breakeven_years"] == pytest.approx(0.1) and decision["upfront_friction"] > 0
        assert decision["approve_sleeve"] and decision["reason"] == "approved"


def test_a_working_client_is_still_approved():
    decision, _ = decide(50, 60)
    assert decision["approve_sleeve"] and decision["reason"] == "approved"


def test_the_planning_age_is_configurable_for_the_request_and_for_the_client():
    assert DEFAULT_PLANNING_AGE == 90
    none_left, _ = decide(65, 65, options={"planning_age": 65})   # no years left to pay the cost back
    assert not none_left["approve_sleeve"] and none_left["reason"] == "break_even_exceeds_limit"
    assert decide(65, 65, options={"planning_age": 70})[0]["approve_sleeve"]            # 5 years is plenty for 0.1
    own = decide(65, 65, client={"planning_age": 66})[0]                                 # the client's own age wins
    assert own["approve_sleeve"]
    assert not decide(65, 65, options={"planning_age": 90}, client={"planning_age": 65})[0]["approve_sleeve"]


def test_a_cost_that_cannot_be_recovered_in_the_horizon_is_still_refused():
    # 85 years old: five years to 90, and a cost that takes far longer than that to earn back
    decision, _ = decide(85, 65, cost_basis=20000, fee_to=0.014)
    assert not decision["approve_sleeve"] and decision["reason"] == "break_even_exceeds_limit"
    assert decision["breakeven_years"] > 5


def test_the_horizon_is_stated_in_the_notes_and_bad_values_are_refused():
    _, out = decide(65, 65)
    assert any("paid back by age 90" in note for note in out["notes"])
    _, out70 = decide(65, 65, options={"planning_age": 70})
    assert any("paid back by age 70" in note for note in out70["notes"])
    for bad in (89.5, "90", 0, 121, True):
        with pytest.raises(ValueError, match="planning_age"):
            decide(65, 65, options={"planning_age": bad})


def test_the_old_reason_name_that_mentioned_retirement_is_gone():
    source = (ROOT / "backtest" / "engine.py").read_text()
    assert "no_sustained_break_even_before_retirement" not in source
    assert "no_sustained_break_even_within_horizon" in source
