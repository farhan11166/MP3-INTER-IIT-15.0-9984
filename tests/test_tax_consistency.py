"""The backtest's day-one sale tax and the projection engine's day-one tax come from the same rules."""
import json
from datetime import date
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


# --- exit charges: a fund's CDSC and an annuity's surrender charge, the same in both engines
def charged_sale():
    """A fund with a 2% CDSC and a non-qualified fixed annuity in contract year 2 of a 7/6/5% schedule (10% free),
    both sold for an ETF, for a 50-year-old single filer in Texas (15% long-term rate, no NIIT, no state tax)."""
    client = {"persona_id": "A", "current_age": 50, "retirement_age": 65, "eval_ages": [65, 90],
              "annual_income_need": 20000, "state_code": "TX", "filing_status": "SINGLE",
              "current_earned_income": 100000, "inflation_assumption": 0.025}
    issued = date.today().replace(year=date.today().year - 1).isoformat()  # one full year ago: contract year 2
    return {"client": client, "options": {"start": "2019-12-31", "end": "2025-12-31"}, "current_holdings": [
        {"holding_id": "h1", "asset_class": "MUTUAL_FUND", "ticker": "FXAIX", "current_market_value": 100000,
         "expense_ratio": 0.0001, "exit_surrender_pct": 0.02, "cost_basis": 60000, "purchase_date": "2015-01-02"},
        {"holding_id": "h2", "asset_class": "FIXED_ANNUITY", "current_market_value": 100000, "cost_basis": 80000,
         "annuity_issue_date": issued, "annuity_wrapper": "non_qualified", "contract_status": "accumulation",
         "annuity_term_years": "7", "surrender_schedule": "7,6,5", "free_withdrawal_pct": 0.10, "payout_rate": 0.05,
         "payout_frequency": "monthly", "payout_start_date": "2040-01-01", "fixed_rate": 0.05}],
        "proposed_options": [{"option_id": "p", "option_name": "Sell both", "holdings": [
            {"replaces": "h1", "asset_class": "ETF", "ticker": "VOO", "proposed_value": 100000, "expense_ratio": 0.0003},
            {"replaces": "h2", "asset_class": "ETF", "ticker": "VOO", "proposed_value": 100000, "expense_ratio": 0.0003}]}]}


def test_a_sale_is_taxed_on_the_gain_after_its_exit_charge():
    client, current, options = intake.convert(charged_sale())
    charges = run(client, current, options["Sell both"], [intake.DEFAULT_SCENARIOS[1]])["scenarios"][0][
        "strategies"]["PI"]["day1_charges"]
    assert charges["tax_capital_gains_tax"] == pytest.approx(0.15 * (100000 * 0.98 - 60000))  # 15% of 38,000
    surrender = 0.06 * 100000 * (1 - 0.10)  # the free 10% is not charged, also on a full surrender
    assert charges["exit_and_surrender"] == pytest.approx(0.02 * 100000 + surrender)
    assert charges["tax_early_withdrawal_penalty"] == pytest.approx(0.10 * (100000 - surrender - 80000))


def test_backtest_and_engine_charge_the_same_exit_charges_and_tax():
    data = charged_sale()
    client, current, options = intake.convert(data)
    engine = run(client, current, options["Sell both"], [intake.DEFAULT_SCENARIOS[1]])["scenarios"][0]["strategies"]["PI"]
    result = service.analyze(data)
    assert result["status"] == "ok"
    backtest = {d["sleeve_id"]: d["upfront_friction"] for d in result["decisions"]}
    charges = engine["day1_charges"]
    assert backtest["h1"] + backtest["h2"] == pytest.approx(charges["total"], abs=1.0)
    assert backtest["h1"] == pytest.approx(0.02 * 100000 + 0.15 * 38000, abs=1.0)


def test_a_typed_expense_ratio_far_from_the_sec_filing_is_flagged():
    if not service._filed_fees("MUTUAL_FUND", "FXAIX").get("expense"):
        pytest.skip("the SEC fund archive is not on this computer")
    data = charged_sale()
    data["current_holdings"][0]["expense_ratio"] = 0.0078
    warnings = service.fund_fee_warnings(data)
    assert len(warnings) == 1 and warnings[0].startswith("FXAIX: the expense ratio entered is 0.78%")
    data["current_holdings"][0]["expense_ratio"] = service._filed_fees("MUTUAL_FUND", "FXAIX")["expense"]
    assert service.fund_fee_warnings(data) == []


def test_annuity_wrapper_covers_traditional_and_roth_iras():
    from backtest.annuity_terms import annuity_account
    assert annuity_account("qualified") == "TRAD_IRA" and annuity_account("Traditional IRA") == "TRAD_IRA"
    assert annuity_account("qualified_roth") == "ROTH_IRA" and annuity_account("Roth IRA") == "ROTH_IRA"
    assert annuity_account("non_qualified") == "TAXABLE" and annuity_account("Non-Qualified") == "TAXABLE"
    assert annuity_account("whatever") is None
    data = charged_sale()
    data["current_holdings"][1]["annuity_wrapper"] = "qualified_roth"
    _, current, _ = intake.convert(data)
    assert current[1]["account"] == "ROTH_IRA"
    data["current_holdings"][1]["annuity_wrapper"] = "qualified"
    assert intake.convert(data)[1][1]["account"] == "TRAD_IRA"
    data["current_holdings"][1]["annuity_wrapper"] = "nonsense"
    with pytest.raises(ValueError, match="annuity_wrapper must be"):
        intake.convert(data)


def test_a_couples_senior_deduction_falls_by_six_percent_of_the_excess_for_each_spouse():
    """$6,000 each, each reduced by 6% of income over $150,000: a couple's $12,000 is gone at $250,000."""
    import taxes
    def tax(income):
        return taxes.total_tax(taxes.Income(ordinary=income), taxes.TaxContext("MFJ", "", 67, 2026, 1.0))
    young = lambda income: taxes.total_tax(taxes.Income(ordinary=income), taxes.TaxContext("MFJ", "", 64, 2026, 1.0))  # noqa: E731
    extra = 2 * taxes.EXTRA_DEDUCTION_65["MFJ"]
    # at $250,000 and above only the ordinary 65+ addition is left, so the gap to a younger couple is that addition's tax
    assert tax(300_000) == pytest.approx(young(300_000 - extra), abs=1.0)
    assert tax(250_000) == pytest.approx(young(250_000 - extra), abs=1.0)
    assert tax(200_000) == pytest.approx(young(200_000 - extra - 6_000), abs=1.0)   # half of the $12,000 is left


def test_todays_snapshot_already_counts_the_tax_the_switch_triggers():
    """A client checked at their current age: the proposal's after-tax wealth is short by the day-1 tax."""
    client = {"current_age": 60, "retirement_age": 65, "earned_income": 100_000, "annual_income_need": 40_000,
              "filing_status": "SINGLE", "state": "", "eval_ages": [60, 70]}
    current = [{"id": "h1", "asset_type": "ETF", "account": "TAXABLE", "value": 500_000, "cost_basis": 100_000}]
    proposed = [{"id": "n1", "asset_type": "ETF", "account": "TAXABLE", "value": 500_000, "funded_from": "TAXABLE"}]
    out = run(client, current, proposed, [{"name": "Base", "rates": {"EQUITY": 0.06}}])["scenarios"][0]["strategies"]
    day1 = out["PI"]["day1_charges"]["tax_total"]
    assert day1 > 50_000
    today = out["PI"]["ages"][60]
    assert today["after_tax_wealth"] == pytest.approx(today["wealth"] - today["tax_owed_on_exit"])
    assert today["tax_owed_on_exit"] >= day1 - 1
