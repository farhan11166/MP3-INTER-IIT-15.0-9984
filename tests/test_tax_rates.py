"""Federal tables read from the provided files, and the client's own federal + state rates for the backtest."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "projections" / "new"))
import taxes  # noqa: E402
from server.tax_rates import FLAT_GAIN, FLAT_ORDINARY, client_tax_rates, total_gain  # noqa: E402


def test_the_federal_tables_come_from_the_provided_files():
    assert taxes.FEDERAL_SOURCE.endswith("LTCG Tax Rates 2026.xlsx") and "Tax Foundation" in taxes.FEDERAL_SOURCE
    brackets, ltcg = taxes.read_federal_files()
    # the IRS 2026 numbers; the file's married-filing-jointly upper limit 758,700 is a typo, the 37% starts above 768,700
    assert [t for t, _ in brackets["MFJ"]] == [0, 24800, 100800, 211400, 403550, 512450, 768700]
    assert [t for t, _ in brackets["SINGLE"]] == [0, 12400, 50400, 105700, 201775, 256225, 640600]
    assert [t for t, _ in brackets["HOH"]] == [0, 17700, 67450, 105700, 201750, 256200, 640600]
    assert [r for _, r in brackets["SINGLE"]] == [.10, .12, .22, .24, .32, .35, .37]
    assert ltcg == {"SINGLE": (49450, 545500), "HOH": (66200, 579600), "MFJ": (98900, 613700), "MFS": (49450, 306850)}
    assert taxes.FED_BRACKETS["MFS"][-1] == (384350, .37)  # no table in the file for married filing separately: kept


def test_a_reshaped_file_is_refused_instead_of_misread(tmp_path):
    import openpyxl
    bad = tmp_path / "brackets.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["2026 Tax Brackets"])
    book.save(bad)
    with pytest.raises(ValueError):
        taxes.read_federal_files(bad, taxes.LTCG_FILE)
    with pytest.raises(ValueError):
        taxes.read_federal_files(taxes.FEDERAL_FILE, bad)


def test_rates_follow_filing_status_income_and_state():
    mfj_fl = client_tax_rates({"filing_status": "MFJ", "state_code": "FL", "current_earned_income": 140000,
                               "current_age": 58, "retirement_age": 62}, gain=0)
    assert mfj_fl["gain"] == pytest.approx(0.15) and mfj_fl["ordinary"] == pytest.approx(0.22)   # no state tax in Florida
    single_ca = client_tax_rates({"filing_status": "SINGLE", "state_code": "CA", "current_earned_income": 145000,
                                  "current_age": 50, "retirement_age": 60}, gain=50000)
    assert single_ca["gain"] > 0.15 + 0.05 and single_ca["ordinary"] > 0.24 + 0.05              # federal plus California
    low = client_tax_rates({"filing_status": "SINGLE", "state_code": "TX", "current_earned_income": 30000,
                            "current_age": 40, "retirement_age": 65}, gain=20000)
    assert low["gain"] == pytest.approx(0.0)                                                     # the 0% gains bracket
    high = client_tax_rates({"filing_status": "SINGLE", "state_code": "TX", "current_earned_income": 700000,
                             "current_age": 50, "retirement_age": 65}, gain=100000)
    assert high["gain"] == pytest.approx(0.238)                                                  # 20% plus 3.8% NIIT
    assert "a single filer with $" in single_ca["note"] and "CA state tax" in single_ca["note"]


def test_a_retired_client_is_taxed_on_retirement_income():
    form = {"filing_status": "SINGLE", "state_code": "TX", "current_age": 70, "retirement_age": 65,
            "current_earned_income": 500000, "other_retire_income": 30000}
    retired = client_tax_rates(form, gain=0)["ordinary"]
    assert retired < 0.15                                                       # taxed on the 30,000 (and the senior deductions)
    assert client_tax_rates({**form, "current_age": 50}, gain=0)["ordinary"] > 0.30  # not on the 500,000 salary of a 50-year-old


def test_missing_information_is_stated_and_never_turned_into_zero_tax():
    none = client_tax_rates({"filing_status": "SINGLE", "state_code": "CA", "current_earned_income": None})
    assert (none["gain"], none["ordinary"]) == (FLAT_GAIN, FLAT_ORDINARY) and "no income" in none["note"]
    assert client_tax_rates(None)["gain"] == FLAT_GAIN
    assumed = client_tax_rates({"current_earned_income": 100000, "current_age": 45})
    assert "Assumed: filing status and state" in assumed["note"] and assumed["ordinary"] == pytest.approx(0.22)   # 100,000 less the deduction is in the 22% bracket
    unknown = client_tax_rates({"filing_status": "SINGLE", "state_code": "ZZ", "current_earned_income": 100000})
    assert (unknown["gain"], unknown["ordinary"]) == (FLAT_GAIN, FLAT_ORDINARY) and "could not be used" in unknown["note"]


def test_total_gain_counts_only_holdings_with_a_cost_basis():
    rows = [{"current_market_value": 50000, "cost_basis": 10000}, {"current_market_value": 20000, "cost_basis": 30000},
            {"current_market_value": 40000, "cost_basis": None}, {"current_market_value": None, "cost_basis": 5}]
    assert total_gain(rows) == 40000   # a loss is not a negative gain, and unknown bases are left out
