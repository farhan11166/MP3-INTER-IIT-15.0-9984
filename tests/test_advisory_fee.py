"""The portfolio's advisory fee: a % of the assets under management, a fixed retainer, or the % plus a performance
fee above a hurdle rate. Entered once for the current portfolio and once per proposed option."""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "projections" / "new"))
from backtest.advisory import equivalent_rate, plan_fee, plan_fees  # noqa: E402
from backtest.runner import _json_client  # noqa: E402
from server import compare_intake as intake  # noqa: E402
import projection  # noqa: E402

PAYLOAD = json.loads((ROOT / "data" / "sample_inputs" / "demos" / "d305_traditional_ira_roth_question.json").read_text(encoding="utf-8"))
AUM = {"fee_type": "aum", "aum_rate": 0.01, "billing_frequency": "annual"}


def _base(current=None, option=None, key="wealth"):
    """(CI, first PI) at the last age in the Base scenario."""
    data = copy.deepcopy(PAYLOAD)
    if current:
        data["current_advisory"] = current
    if option:
        data["proposed_options"][0]["advisory"] = option
    client, holdings, options = intake.convert(data)
    result = projection.run_options(client, holdings, options, intake.DEFAULT_SCENARIOS)
    block = next(s for s in next(iter(result.values()))["scenarios"] if s["name"] == "Base")
    age = max(block["strategies"]["CI"]["ages"])
    return tuple(block["strategies"][side]["ages"][age][key] for side in ("CI", "PI"))


def test_billing_more_often_takes_a_part_of_the_rate_each_time():
    assert plan_fee(AUM)["aum_rate"] == pytest.approx(0.01)
    quarterly = plan_fee({**AUM, "billing_frequency": "quarterly"})["aum_rate"]
    assert quarterly == pytest.approx(1 - (1 - 0.0025) ** 4) and quarterly < 0.01
    assert plan_fee({"fee_type": "retainer", "retainer_amount": 500, "billing_frequency": "monthly"})["retainer"] == 6000
    assert plan_fee({"fee_type": "none"}) == {"aum_rate": 0.0, "retainer": 0.0, "performance_rate": 0.0, "hurdle_rate": 0.0}
    assert plan_fee(None) is None


@pytest.mark.parametrize("form, word", [
    ({"fee_type": "aum", "aum_rate": 1}, "aum_rate"),                       # 1 typed for 1%
    ({"fee_type": "aum"}, "aum_rate"),
    ({"fee_type": "retainer", "billing_frequency": "monthly"}, "retainer_amount"),
    ({"fee_type": "aum_performance", "aum_rate": 0.01}, "hurdle_rate"),
    ({"fee_type": "aum", "aum_rate": 0.01, "billing_frequency": "weekly"}, "billing_frequency"),
    ({"fee_type": "wrap"}, "fee_type"),
])
def test_a_fee_that_cannot_be_read_is_refused(form, word):
    with pytest.raises(ValueError, match=word):
        plan_fee(form)


def test_no_fee_entered_leaves_the_request_untouched():
    assert plan_fees(PAYLOAD) == (None, [None] * len(PAYLOAD["proposed_options"]))
    _, holdings, options = intake.convert(PAYLOAD)
    assert all("plan_advisory" not in spec for spec in holdings + [s for plan in options.values() for s in plan])
    assert _base(key="cumulative_advisory_fees") == (0.0, 0.0)


def test_an_aum_fee_is_paid_by_both_portfolios_unless_the_option_has_its_own():
    free = _base()
    both = _base(AUM)
    assert both[0] < free[0] and both[1] < free[1]
    assert all(fee > 0 for fee in _base(AUM, key="cumulative_advisory_fees"))
    only_current = _base(AUM, {"fee_type": "none"})
    assert only_current[0] == pytest.approx(both[0]) and only_current[1] == pytest.approx(free[1])
    only_option = _base(None, AUM)
    assert only_option[0] == pytest.approx(free[0]) and only_option[1] == pytest.approx(both[1])


def test_a_retainer_costs_the_same_dollars_whatever_the_portfolio_is_worth():
    retainer = {"fee_type": "retainer", "retainer_amount": 1000, "billing_frequency": "quarterly"}
    ci_fees, pi_fees = _base(retainer, key="cumulative_advisory_fees")
    assert ci_fees == pytest.approx(pi_fees) and ci_fees > 4000 * 25   # $4,000 a year, raised by inflation, to age 90
    assert _base(retainer)[0] < _base()[0]


def test_the_performance_fee_is_charged_only_above_the_hurdle():
    aum_only = _base(AUM, key="cumulative_advisory_fees")[0]
    never = _base({**AUM, "fee_type": "aum_performance", "hurdle_rate": 0.50, "performance_fee_rate": 0.2}, key="cumulative_advisory_fees")[0]
    always = _base({**AUM, "fee_type": "aum_performance", "hurdle_rate": 0.0, "performance_fee_rate": 0.2}, key="cumulative_advisory_fees")[0]
    assert never == pytest.approx(aum_only) and always > aum_only


def test_one_year_of_each_fee_by_hand():
    from assets import new_position, normalise
    def year(plan, gain):
        spec = normalise({"id": "a", "asset_type": "ETF", "value": 100_000.0})
        position = new_position(spec, 100_000.0 + gain, 100_000.0)
        return projection._advisory_fee([position], plan, 100_000.0, gain, 1.0), position.value
    assert year({"aum_rate": 0.01, "retainer": 0.0, "performance_rate": 0.0, "hurdle_rate": 0.0}, 8000) == pytest.approx((1000, 107_000))
    assert year({"aum_rate": 0.0, "retainer": 2400.0, "performance_rate": 0.0, "hurdle_rate": 0.0}, 8000)[0] == pytest.approx(2400)
    # 9% before the fee, 1% AUM leaves 8%; hurdle 6%: 20% of the 2% above it = $400 on top of the $1,000
    assert year({"aum_rate": 0.01, "retainer": 0.0, "performance_rate": 0.2, "hurdle_rate": 0.06}, 9000)[0] == pytest.approx(1400)
    assert year({"aum_rate": 0.01, "retainer": 0.0, "performance_rate": 0.2, "hurdle_rate": 0.06}, 5000)[0] == pytest.approx(1000)


def test_the_history_replay_charges_the_fee_as_a_yearly_rate_and_trades_nothing_for_it():
    data = copy.deepcopy(PAYLOAD)
    plain = _json_client(data).proposals[0].sleeves
    data["current_advisory"] = AUM
    data["proposed_options"][0]["advisory"] = {"fee_type": "retainer", "retainer_amount": 7500, "billing_frequency": "annual"}
    sleeves = _json_client(data).proposals[0].sleeves
    total = sum(s.proposed.value for s in sleeves)
    assert all(s.current.advisory_fee == pytest.approx(p.current.advisory_fee + 0.01) for s, p in zip(sleeves, plain))
    assert all(s.proposed.advisory_fee == pytest.approx(p.proposed.advisory_fee + 7500 / total) for s, p in zip(sleeves, plain))
    assert [s.action for s in sleeves] == [p.action for p in plain]
    assert equivalent_rate(None, 1000) == 0.0


def test_a_proposal_that_only_changes_the_adviser_shows_up_in_the_history_backtest():
    """A kept holding pays the proposal's advisory fee from day one: with no trades, a cheaper adviser still ends ahead."""
    import json
    from pathlib import Path
    from server import service
    data = json.loads((Path(__file__).resolve().parent.parent / "data/sample_inputs/demos/d301_funded_pre_retiree.json").read_text())
    for holding in data["current_holdings"]:
        holding.pop("advisory_fee", None)
    data["current_advisory"] = {"fee_type": "aum", "aum_rate": 0.02, "billing_frequency": "annual"}
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "Only the adviser", "holdings": [],
                                 "advisory": {"fee_type": "none"}}]
    metrics = service.analyze(data)["series"][0]["window_metrics"]
    assert metrics["PI"]["ending_value"] > metrics["CI"]["ending_value"] * 1.05
