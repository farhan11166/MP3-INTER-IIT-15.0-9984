"""A precious-metal commodity product (gold in GLD, ...) in the after-tax comparison: the server takes it once its
product and tax treatment are given, and says which field is missing otherwise (server/compare_intake.py)."""
import sys
from pathlib import Path

import pytest

from server import service
from server.compare_intake import convert

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "projections" / "new"))
from assets import gain_income  # noqa: E402
from taxes import Income  # noqa: E402

GOLD = {"holding_id": "metal", "asset_class": "COMMODITY", "commodity": "GOLD", "current_market_value": 10_000,
        "account_tax_wrapper": "TAXABLE", "cost_basis": 6_000, "purchase_date": "2020-10-24",
        "commodity_product": "GLD", "commodity_tax_treatment": "collectibles", "commodity_exit_fee": 0.001}
CASH = {"holding_id": "cash", "asset_class": "MONEY_MARKET", "current_market_value": 5_000, "account_tax_wrapper": "TAXABLE"}


def intake(metal=None, proposed=None):
    return {"client": {"current_age": 50, "retirement_age": 65, "annual_income_need": 20_000, "filing_status": "SINGLE",
                       "state_code": "CA", "eval_ages": [65, 90]},
            "current_holdings": [{**GOLD, **(metal or {})}, CASH],
            "proposed_options": [{"option_name": "Option", "holdings": proposed if proposed is not None else [
                {"replaces": "metal", "asset_class": "COMMODITY", "commodity": "GOLD", "proposed_value": 5_000},
                {"replaces": "cash", "asset_class": "MONEY_MARKET", "proposed_value": 10_000}]}]}


def test_a_gold_product_with_its_terms_gets_a_verdict():
    out = service.compare_intake({**intake(), "compare": {"n_draws": 8}})
    assert out["overall"]["Option"]["verdict"] in {"Switch", "Leans switch", "Leans keep", "Keep"}


def test_the_current_product_carries_its_tax_terms_and_sale_fee():
    _, current, options = convert(intake())
    assert current[0]["asset_type"] == "GOLD"
    assert (current[0]["name"], current[0]["gain_treatment"], current[0]["exit_fee_pct"]) == ("GLD", "collectibles", 0.001)
    # the same metal with no product named is the current product kept (a part of it here)
    assert {"id": "metal", "keep": "metal", "value": 5000.0} in options["Option"]


def test_another_metal_or_product_is_a_sale_and_a_purchase():
    silver = [{"replaces": "metal", "asset_class": "COMMODITY", "commodity": "SILVER", "commodity_product": "SLV",
               "proposed_value": 10_000}]
    _, _, options = convert(intake(proposed=silver))
    bought = next(row for row in options["Option"] if not row.get("keep"))
    assert (bought["asset_type"], bought["name"]) == ("GOLD", "SLV")   # silver uses the precious-metal model
    assert "gain_treatment" not in bought                              # a purchase with none: a collectible
    iau = [{"replaces": "metal", "asset_class": "COMMODITY", "commodity": "GOLD", "commodity_product": "IAU",
            "proposed_value": 10_000}]
    _, _, options = convert(intake(proposed=iau))
    assert not any(row.get("keep") == "metal" for row in options["Option"])


@pytest.mark.parametrize(("metal", "proposed", "message"), [
    ({"commodity_product": ""}, None, "product name or ticker"),
    ({"commodity_tax_treatment": ""}, None, "tax treatment on sale"),
    ({"commodity": "WTI"}, None, "gold, silver and platinum products only"),
    ({}, [{"replaces": "metal", "asset_class": "COMMODITY", "commodity": "SILVER", "proposed_value": 10_000}],
     "product name or ticker"),
])
def test_a_commodity_row_that_cannot_be_modelled_says_what_is_missing(metal, proposed, message):
    with pytest.raises(ValueError, match=message):
        convert(intake(metal, proposed))


def test_inside_an_ira_the_tax_treatment_is_not_needed():
    _, current, _ = convert(intake({"commodity_tax_treatment": "", "account_tax_wrapper": "TRAD_IRA"}))
    assert current[0]["asset_type"] == "GOLD" and "gain_treatment" not in current[0]


@pytest.mark.parametrize(("treatment", "short", "expected"), [
    (None, True, Income(collectibles=100, nii=100)),            # unchanged default: gold is a collectible
    ("collectibles", False, Income(collectibles=100, nii=100)),
    ("collectibles", True, Income(ordinary=100, nii=100)),     # held a year or less: ordinary income
    ("standard_capital", False, Income(ltcg=100, nii=100)),
    ("section_1256", True, Income(ordinary=40, ltcg=60, nii=100)),   # 60/40 whatever the holding period
])
def test_a_sale_gain_is_taxed_by_the_products_treatment(treatment, short, expected):
    assert gain_income({"gain_treatment": treatment, "short_term_gain": short}, "GOLD", 100) == expected


def test_a_loss_stays_a_capital_loss():
    assert gain_income({"gain_treatment": "section_1256", "short_term_gain": False}, "GOLD", -50) == Income(ltcg=-50, nii=-50)
    assert gain_income({"gain_treatment": "collectibles", "short_term_gain": True}, "GOLD", -50) == Income(collectibles=-50, nii=-50)
