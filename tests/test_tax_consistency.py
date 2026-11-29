"""The backtest's day-one sale tax and the projection engine's day-one tax come from the same rules."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "projections" / "new"))

from server import compare_intake as intake, service  # noqa: E402
from server.tax_rates import client_tax_rates, switch_sales  # noqa: E402
from projection import build_portfolio, run  # noqa: E402

SAMPLES = ROOT / "data" / "sample_inputs"


def example(sold_value=50000, basis=10000):
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text(encoding="utf-8"))
    data["current_holdings"][0].update(current_market_value=sold_value, cost_basis=basis, exit_surrender_pct=0)
    data["proposed_options"][0]["holdings"][0]["proposed_value"] = sold_value
    return data


def engine_day_one_tax(data):
    client, current, options = intake.convert(data)
    scenario = intake.DEFAULT_SCENARIOS[1]
    block = run(client, current, next(iter(options.values())), [scenario])["scenarios"][0]
    return block["strategies"]["PI"]["day1_charges"]["tax_capital_gains_tax"]


@pytest.mark.parametrize("sold_value,basis", [(50000, 10000), (50000, 49000), (200000, 20000), (400000, 50000)])
def test_backtest_and_engine_charge_the_same_tax_on_the_same_sale(sold_value, basis):
    data = example(sold_value, basis)
    engine = engine_day_one_tax(data)
    backtest = service.analyze(data)["results"][1]["day1_cap_gains_tax"]
    assert backtest == pytest.approx(engine, rel=0.06, abs=50)  # the engine also stacks the year's other investment income


def test_a_bigger_sale_is_taxed_at_a_higher_average_rate():
    small, big = example(50000, 40000), example(400000, 40000)
    rate = lambda d: service.analyze(d)["results"][1]["day1_cap_gains_tax"] / (d["current_holdings"][0]["current_market_value"] - 40000)  # noqa: E731
    assert rate(big) > rate(small)


def test_switch_sales_reads_what_each_option_sells():
    data = example()
    sales = switch_sales(data)
    assert sales["pi1"]["gain"] == pytest.approx(40000) and sales["pi1"]["ordinary"] == 0
    assert sales["pi2"]["gain"] == pytest.approx(20000)          # sells half of the first sleeve
    assert switch_sales({"client": {}}) == {}                    # unusable input: no per-option rates, flat rates stay


def test_rates_set_in_the_request_still_win():
    data = example()
    data["options"] = {**data["options"], "gain_tax_rate": 0.15}
    out = service.analyze(data)
    assert out["results"][1]["day1_cap_gains_tax"] == pytest.approx(0.15 * 40000)
    assert out["notes"][0] == "The tax rates were set in the request options."
    assert not any("charged at the client's rate on what that option sells" in n for n in out["notes"])


def test_the_asset_score_uses_the_clients_rates_not_15_and_24():
    from scoring import config as C
    from scoring.rates import client_rates, flat_rates
    client = {"current_age": 50, "retirement_age": 60, "earned_income": 145000, "state": "CA", "filing_status": "SINGLE"}
    rich = client_rates(client, [{"value": 300000, "cost_basis": 50000, "account": "TAXABLE"}])
    poor = client_rates({**client, "earned_income": 30000, "state": ""}, [{"value": 60000, "cost_basis": 50000, "account": "TAXABLE"}])
    assert rich["qualified"] > C.QUALIFIED_TAX > poor["qualified"] and rich["ordinary"] > poor["ordinary"]
    assert rich["collectibles"] > rich["qualified"]
    assert client_rates({**client, "earned_income": 0}, [])["ordinary"] == flat_rates()["ordinary"]  # no income: flat fallback
    assert client_rates(client, [])["note"] != flat_rates()["note"]


def test_a_taxable_annuity_gain_is_taxed_as_ordinary_income_like_the_engine():
    sys.path.insert(0, str(ROOT / "tests"))
    from test_price_indexes import FA, _annuity_case
    data = _annuity_case("FIXED_ANNUITY", **{**FA, "cost_basis": 60000})
    client, current, options = intake.convert(data)
    day1 = run(client, current, next(iter(options.values())), [intake.DEFAULT_SCENARIOS[1]])["scenarios"][0]["strategies"]["PI"]["day1_charges"]
    backtest = next(r for r in service.analyze(data)["results"] if r["strategy_type"] == "PI")["day1_cap_gains_tax"]
    assert backtest == pytest.approx(day1["tax_distribution_tax"], rel=0.06)   # ordinary rate on the $40,000 gain, not 24% capital gains
    assert backtest > 40000 * client_tax_rates(data["client"], gain=40000)["gain"]


def test_early_penalty_on_an_annuity_gain_matches_the_engine_and_stops_at_60():
    import taxes
    from backtest import engine as backtest_engine
    assert (backtest_engine.EARLY_PENALTY, backtest_engine.PENALTY_FREE_AGE) == (taxes.EARLY_PENALTY, taxes.PENALTY_FREE_AGE)
    sys.path.insert(0, str(ROOT / "tests"))
    from test_price_indexes import FA, _annuity_case

    def both(age):
        data = _annuity_case("FIXED_ANNUITY", **{**FA, "cost_basis": 60000})
        data["client"].update(current_age=age, retirement_age=max(65, age + 3))
        client, current, options = intake.convert(data)
        day1 = run(client, current, next(iter(options.values())), [intake.DEFAULT_SCENARIOS[1]])["scenarios"][0]["strategies"]["PI"]["day1_charges"]
        row = next(r for r in service.analyze(data)["results"] if r["strategy_type"] == "PI")
        return row["day1_early_penalty_tax"], day1["tax_early_withdrawal_penalty"]
    backtest, engine = both(50)
    assert backtest > 0 and backtest == pytest.approx(engine, rel=0.06)
    assert both(60) == (0.0, 0.0) and both(62) == (0.0, 0.0)


def test_a_penalty_rate_on_the_sleeve_replaces_the_automatic_one():
    from backtest.engine import Holding, Sleeve
    assert Sleeve("a", Holding("SP500_INDEX", 1), Holding("SP500_INDEX", 1), "LIQUIDATE_AND_REBUY").early_penalty_rate == 0.0
