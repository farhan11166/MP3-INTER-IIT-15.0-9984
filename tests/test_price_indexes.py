"""Dow Jones, Nasdaq Composite and Russell 2000 price-index providers and their use in a backtest."""
import json
from datetime import date
from pathlib import Path

import pytest

from backtest.contracts import AssetRequest, HistoryUnavailable
from backtest.registry import Registry
from server import service

ROOT = Path(__file__).resolve().parent.parent
KINDS = [("DJIA_INDEX", "DJIA"), ("NASDAQ_INDEX", "NASDAQ"), ("RUSSELL2000_INDEX", "RUSSELL2000")]


@pytest.mark.parametrize("kind,name", KINDS)
def test_real_files_give_monthly_price_return_history(kind, name):
    series = Registry().history(AssetRequest(kind, name), date(2015, 12, 31), date(2025, 12, 31), "monthly")
    assert series.return_basis == "price_return" and len(series.points) == 121
    assert series.points[0][0] == date(2015, 12, 31) and series.points[-1][0] == date(2025, 12, 31)
    assert all(level > 0 for _, level in series.points)


def test_identifier_aliases_and_default_identifier():
    registry = Registry()
    alias = registry.history(AssetRequest("NASDAQ_INDEX", "ixic"), date(2020, 1, 31), date(2020, 12, 31), "monthly")
    assert len(alias.points) == 12
    with pytest.raises(HistoryUnavailable) as error:
        registry.history(AssetRequest("NASDAQ_INDEX", "SP500"), date(2020, 1, 31), date(2020, 12, 31), "monthly")
    assert error.value.code == "unknown_index"


def test_monthly_only_indexes_refuse_daily_and_out_of_range_requests():
    registry = Registry()
    with pytest.raises(HistoryUnavailable) as error:
        registry.history(AssetRequest("DJIA_INDEX", "DJIA"), date(2020, 1, 1), date(2020, 6, 30), "daily")
    assert error.value.code == "unsupported_frequency"
    with pytest.raises(HistoryUnavailable) as error:
        registry.history(AssetRequest("RUSSELL2000_INDEX", "RUSSELL2000"), date(1980, 1, 31), date(1985, 1, 31), "monthly")
    assert error.value.code == "partial_coverage"
    daily = registry.history(AssetRequest("NASDAQ_INDEX", "NASDAQ"), date(2020, 1, 2), date(2020, 3, 31), "daily")
    assert daily.frequency == "daily" and len(daily.points) > 50


def test_unfinished_last_month_is_dropped(tmp_path):
    (tmp_path / "dow_jones_DJA_monthly.csv").write_text(
        "month,last_trading_date,close,monthly_return_pct\n1999-12,1999-12-31,100.0,\n"
        "2000-01,2000-01-31,110.0,10\n2000-02,2000-02-10,120.0,9\n", encoding="utf-8")
    spec = tmp_path / "providers.json"
    spec.write_text(json.dumps({"DJIA_INDEX": {"label": "x", "module": "backtest.providers.annuities.dow_jones_index",
                                               "modes": ["observed"], "frequency": "monthly", "files": ["dow_jones_DJA_monthly.csv"]}}))
    registry = Registry(spec, tmp_path)
    assert max(registry.provider("DJIA_INDEX").monthly) == date(2000, 1, 31)


@pytest.mark.parametrize("kind,name", KINDS)
def test_each_index_runs_a_backtest_next_to_the_s_and_p(kind, name):
    data = json.loads((ROOT / "data" / "sample_inputs" / "p103_pre_retiree.json").read_text())
    data["current_holdings"] = [
        {"asset_class": kind, "current_market_value": 300000, "holding_id": "h1", "ticker": None},
        {"asset_class": "SP500_INDEX", "current_market_value": 150000, "holding_id": "h2", "ticker": "SP500"}]
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "All S&P", "holdings": [
        {"replaces": "h1", "asset_class": "SP500_INDEX", "proposed_value": 0, "ticker": "SP500"},
        {"replaces": "h2", "asset_class": "SP500_INDEX", "proposed_value": 450000, "ticker": "SP500"}]}]
    out = service.analyze(data)
    assert out["status"] == "ok", out.get("holdings")


def test_the_projection_and_after_tax_comparison_accept_the_new_kinds():
    projected = service.project({"asset_type": "NASDAQ_INDEX", "amount": 1000, "years": 5, "n_paths": 100})
    assert projected["table"]
    from server.compare_intake import ASSET_MAP
    assert all(code in ASSET_MAP for code, _ in KINDS)


def test_annuity_backtest_script_prints_the_three_tables_on_real_index_levels():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, str(ROOT / "backtest" / "Annuities" / "Annuity_backtest.py")], cwd=ROOT,
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-500:]
    for text in ("Nasdaq Composite price index", "Russell 2000 price index", "A. Switch on", "B. Switch made", "C. Switch on",
                 "PI ahead of CI after tax"):
        assert text in out.stdout


# ----------------------------- indexed annuity: cap, floor, participation -----------------------------
from backtest.providers.annuities.crediting import credited_levels, credited_rate  # noqa: E402
from backtest.providers.annuities.indexed_annuity import parse_terms  # noqa: E402


def test_credited_rate_is_clamped_by_floor_and_cap_and_scaled_by_participation():
    assert credited_rate(0.30, cap=0.06, floor=0.0, participation=1.0) == 0.06  # capped
    assert credited_rate(-0.20, cap=0.06, floor=0.0, participation=1.0) == 0.0  # the floor protects a fall
    assert credited_rate(0.04, cap=0.06, floor=0.0, participation=1.0) == pytest.approx(0.04)
    assert credited_rate(0.10, cap=0.12, floor=0.01, participation=0.5) == pytest.approx(0.05)  # half the return
    assert credited_rate(0.01, cap=0.12, floor=0.02, participation=0.5) == 0.02  # below the floor: the floor
    with pytest.raises(ValueError):
        credited_rate(0.1, cap=0.01, floor=0.05, participation=1.0)


def test_value_steps_on_anniversaries_and_is_flat_in_between():
    days = [date(2020 + (m // 12), m % 12 + 1, 28) for m in range(25)]
    index = [(d, 100.0 * (1.02 ** m)) for m, d in enumerate(days)]  # +2% a month, about 26.8% a year
    out = credited_levels(index, cap=0.06, floor=0.0, participation=1.0)
    assert [v for _, v in out[:12]] == [100.0] * 12  # nothing credited before the first anniversary
    assert out[12][1] == pytest.approx(106.0)  # capped at 6%
    assert [v for _, v in out[13:24]] == [out[12][1]] * 11 and out[24][1] == pytest.approx(106.0 * 1.06)


def test_provider_matches_a_hand_calculation_on_the_real_sp500_file():
    registry = Registry()
    start, end = date(2015, 12, 31), date(2017, 12, 31)
    index = dict(registry.history(AssetRequest("SP500_INDEX", "SP500"), start, end, "monthly").points)
    series = registry.history(AssetRequest("INDEXED_ANNUITY", "SP500:0.06:0:1"), start, end, "monthly")
    by_day = dict(series.points)
    first = min(0.06, max(0.0, index[date(2016, 12, 31)] / index[start] - 1))
    second = min(0.06, max(0.0, index[date(2017, 12, 31)] / index[date(2016, 12, 31)] - 1))
    assert by_day[date(2016, 12, 31)] == pytest.approx(100 * (1 + first))
    assert by_day[end] == pytest.approx(100 * (1 + first) * (1 + second))
    assert series.return_basis == "total_return" and "cap 6.00%" in series.source


def test_bad_annuity_terms_are_refused_with_the_format():
    for bad in ("FTSE:0.06:0:1", "SP500:0.01:0.05:1", "SP500:0.06:0", "", "SP500:x:0:1"):
        with pytest.raises(HistoryUnavailable) as error:
            parse_terms(bad)
        assert error.value.code == "invalid_terms" and "INDEX:CAP:FLOOR:PARTICIPATION" in str(error.value)


CONTRACT = {"annuity_issue_date": "2024-06-30", "annuity_wrapper": "non_qualified", "contract_status": "accumulation",
            "annuity_term_years": 20, "surrender_schedule": "7, 6, 5, 4, 3, 2, 1", "free_withdrawal_pct": 0.10,
            "payout_rate": 0.03, "payout_frequency": "quarterly", "payout_start_date": "2044-06-30"}
FIA = {"annuity_index": "SP500", "cap_rate": 0.10, "floor_rate": 0.02, "participation_rate": 1.0, **CONTRACT}
FA = {"fixed_rate": 0.04, **CONTRACT}
HIDDEN = {"ticker": None, "industry": None, "stock_size": None, "confirmed_us_common_stock": None}


def _annuity_case(kind, **terms):
    data = json.loads((ROOT / "data" / "sample_inputs" / "p102_mid_career.json").read_text())
    data["current_holdings"] = [{**HIDDEN, "asset_class": kind, "current_market_value": 100000, "holding_id": "h1", **terms}]
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "To S&P", "holdings": [
        {**HIDDEN, "replaces": "h1", "asset_class": "SP500_INDEX", "ticker": "SP500", "proposed_value": 100000}]}]
    return data


def test_indexed_annuity_backtest_explains_its_terms_and_changes_with_them():
    default, rich = (service.analyze(_annuity_case("INDEXED_ANNUITY", **{**FIA, "cap_rate": cap})) for cap in (0.04, 0.12))
    assert default["status"] == rich["status"] == "ok"
    note = next(n for n in default["notes"] if n.startswith("Fixed index annuity"))
    assert "4.0%" in note and "2.0%" in note and "flat between anniversaries" in note and "terms you entered" in note
    cagr = lambda out: next(r for r in out["results"] if r["strategy_type"] == "CI")["backtest_10yr_net_cagr"]  # noqa: E731
    assert cagr(rich) > cagr(default) > 0  # a higher cap credits more
    bad = service.analyze(_annuity_case("INDEXED_ANNUITY", **{**FIA, "annuity_index": "FTSE"}))
    assert bad["status"] == "incomplete" and "INDEX:CAP:FLOOR:PARTICIPATION" in bad["holdings"][0]["message"]


def test_annuity_terms_are_required_and_there_are_no_defaults():
    for kind, terms in (("INDEXED_ANNUITY", FIA), ("FIXED_ANNUITY", FA)):
        for left_out in terms:
            partial = {k: v for k, v in terms.items() if k != left_out}
            with pytest.raises(ValueError, match="needs .*no defaults"):
                service.analyze(_annuity_case(kind, **partial))
        with pytest.raises(ValueError, match="needs"):
            service.analyze(_annuity_case(kind))  # nothing entered


def test_fixed_annuity_compounds_at_its_guaranteed_rate_and_is_backtested():
    registry = Registry()
    series = registry.history(AssetRequest("FIXED_ANNUITY", "FIXED:0.04"), date(2015, 12, 31), date(2025, 12, 31), "monthly")
    assert len(series.points) == 121 and series.points[-1][1] == pytest.approx(100 * 1.04 ** 10)
    assert series.return_basis == "total_return" and "guaranteed 4.00%" in series.source
    for bad in ("4%", "FIXED", "FIXED:abc", "FLAT:0.04"):
        with pytest.raises(HistoryUnavailable):
            registry.history(AssetRequest("FIXED_ANNUITY", bad), date(2020, 12, 31), date(2021, 12, 31), "monthly")
    out = service.analyze(_annuity_case("FIXED_ANNUITY", **FA))
    assert out["status"] == "ok" and any(n.startswith("Fixed annuity: the value compounds at its guaranteed 4.00%") for n in out["notes"])
    ci = next(r for r in out["results"] if r["strategy_type"] == "CI")
    assert ci["backtest_10yr_net_cagr"] == pytest.approx(0.04, abs=0.002)


def test_payout_rate_is_per_payout_and_the_term_locks_the_money():
    from backtest.runner import _holding
    quarterly = _holding({**HIDDEN, "asset_class": "FIXED_ANNUITY", **FA}, 1000.0)
    yearly = _holding({**HIDDEN, "asset_class": "FIXED_ANNUITY", **{**FA, "payout_frequency": "annual"}}, 1000.0)
    assert quarterly.payout_rate == pytest.approx(0.12) and yearly.payout_rate == pytest.approx(0.03)  # 3% x 4 payouts
    assert quarterly.lockup_years == 20 and quarterly.fixed_rate == pytest.approx(0.04)
    with pytest.raises(ValueError, match="payout_frequency"):
        _holding({**HIDDEN, "asset_class": "FIXED_ANNUITY", **{**FA, "payout_frequency": "weekly"}}, 1000.0)


def test_every_supported_asset_runs_together_and_the_notes_explain_the_limits():
    hidden = {"ticker": None, "industry": None, "stock_size": None, "confirmed_us_common_stock": None}
    data = json.loads((ROOT / "data" / "sample_inputs" / "p102_mid_career.json").read_text())
    kinds = [("SP500_INDEX", "SP500"), ("NASDAQ_INDEX", None), ("INDIVIDUAL_STOCK", "AAPL"), ("TREASURY", None),
             ("INDEXED_ANNUITY", None), ("MONEY_MARKET", None)]
    data["current_holdings"] = [{**hidden, "asset_class": c, "ticker": t, "current_market_value": 20000,
                                 "holding_id": f"h{i}", **(FIA if c == "INDEXED_ANNUITY" else {}),
                                 **({"cost_basis": 20000} if c == "INDIVIDUAL_STOCK" else {})}  # a stock sale needs its basis
                                for i, (c, t) in enumerate(kinds, 1)]
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "All to cash and S&P", "holdings": [
        {**hidden, "replaces": f"h{i}", "asset_class": "SP500_INDEX" if i % 2 else "MONEY_MARKET",
         "ticker": "SP500" if i % 2 else None, "proposed_value": 20000} for i in range(1, 7)]}]
    out = service.analyze(data)
    assert out["status"] == "ok", out.get("holdings")
    text = " ".join(out["notes"])
    assert "price only" in text and "Fixed index annuity" in text and "total return" in text


def test_a_fund_or_stock_series_still_cannot_mix_price_and_total_return():
    # the tolerance is only for the three price-only indexes; the engine still refuses other mismatches
    from backtest.engine import PRICE_ONLY_ALLOWED
    assert set(PRICE_ONLY_ALLOWED) == {"DJIA_INDEX", "NASDAQ_INDEX", "RUSSELL2000_INDEX"}


def test_after_tax_comparison_credits_an_annuity_through_its_entered_terms():
    from server.compare_intake import convert
    data = json.loads((ROOT / "data" / "sample_inputs" / "p102_mid_career.json").read_text())
    def credited(kind="INDEXED_ANNUITY", **terms):
        data["current_holdings"] = [{**HIDDEN, "asset_class": kind, "current_market_value": 1000, "holding_id": "h1", **terms}]
        data["proposed_options"] = []
        return convert(data)[1][0]["expected_return"]
    from server.compare_intake import BASE_EQUITY_RATE
    assert credited(**FIA) == pytest.approx(min(max(BASE_EQUITY_RATE, 0.02), 0.10))   # the Base equity rate inside a 2%-10% band
    assert credited(**{**FIA, "cap_rate": 0.04}) == pytest.approx(0.04)                  # capped
    assert credited(**{**FIA, "participation_rate": 0.5}) == pytest.approx(min(max(0.5 * BASE_EQUITY_RATE, 0.02), 0.10))
    assert credited(**{**FIA, "floor_rate": 0.03, "participation_rate": 0.1}) == pytest.approx(0.03)  # the floor
    assert credited("FIXED_ANNUITY", **FA) == pytest.approx(0.04)                        # the guaranteed rate
    with pytest.raises(ValueError, match="needs"):
        credited(**{k: v for k, v in FIA.items() if k != "cap_rate"})


# ----------------------------- the whiteboard's annuity inputs -----------------------------
def test_surrender_charge_comes_from_the_schedule_and_the_contract_year():
    from datetime import date as d
    from backtest.annuity_terms import contract_year, parse_schedule, surrender_charge
    assert contract_year("2024-06-30", d(2026, 11, 24)) == 3            # two full years done: year 3
    assert contract_year("2024-12-31", d(2026, 11, 24)) == 2            # the second anniversary has not come yet
    assert parse_schedule("7, 6, 5") == [0.07, 0.06, 0.05] and parse_schedule("0") == [0.0] and parse_schedule("") == []
    year, rate, effective = surrender_charge({**FA, "annuity_issue_date": "2024-06-30"}, d(2026, 11, 24))
    assert (year, rate) == (3, 0.05) and effective == pytest.approx(0.05 * 0.9)   # 5%, on the part above 10% free
    assert surrender_charge({**FA, "annuity_issue_date": "2010-01-01"}, d(2026, 11, 24))[1] == 0.0  # past the schedule
    for bad in ("7, x", "7, 120", "-1"):
        with pytest.raises(ValueError):
            parse_schedule(bad)
    with pytest.raises(ValueError, match="future"):
        contract_year("2030-01-01", d(2026, 11, 24))


def test_selling_an_annuity_pays_its_surrender_charge_in_the_backtest():
    out = service.analyze(_annuity_case("FIXED_ANNUITY", **FA))
    assert out["status"] == "ok"
    note = next(n for n in out["notes"] if n.startswith("Fixed Annuity h1: contract year"))
    assert "surrender charge 5.0%" in note and "4.50%" in note and "10% free withdrawal" in note
    pi = next(r for r in out["results"] if r["strategy_type"] == "PI")
    assert pi["day1_exit_surrender_cost"] == pytest.approx(100000 * 0.05 * 0.9)   # $4,500 on a $100,000 contract


def test_an_annuitised_contract_cannot_be_sold_and_the_wrapper_and_payout_amount_are_read():
    from backtest.runner import _holding
    with pytest.raises(ValueError, match="annuitised"):
        service.analyze(_annuity_case("FIXED_ANNUITY", **{**FA, "contract_status": "annuitised"}))
    kept = _annuity_case("FIXED_ANNUITY", **{**FA, "contract_status": "annuitised"})
    kept["proposed_options"][0]["holdings"] = [{**HIDDEN, "replaces": "h1", "asset_class": "FIXED_ANNUITY",
                                                "proposed_value": 100000, **{**FA, "contract_status": "annuitised"}}]
    assert service.analyze(kept)["status"] == "ok"       # keeping it as it is is fine
    qualified = _holding({**HIDDEN, "asset_class": "FIXED_ANNUITY", **{**FA, "annuity_wrapper": "qualified"}}, 1000.0)
    assert qualified.wrapper == "TRAD_IRA"
    assert _holding({**HIDDEN, "asset_class": "FIXED_ANNUITY", **FA}, 1000.0).wrapper == "TAXABLE_BROKERAGE"
    amount = {k: v for k, v in FA.items() if k != "payout_rate"}
    paid = _holding({**HIDDEN, "asset_class": "FIXED_ANNUITY", **amount, "payout_amount": 6000}, 100000.0)
    assert paid.payout_rate == pytest.approx(0.06 * 4)    # $6,000 a quarter on $100,000 is 6% a payout, 24% a year
    with pytest.raises(ValueError, match="payout rate or amount"):
        _holding({**HIDDEN, "asset_class": "FIXED_ANNUITY", **amount}, 100000.0)


def test_the_after_tax_comparison_charges_the_schedule_and_uses_the_wrapper():
    from server.compare_intake import convert
    data = _annuity_case("FIXED_ANNUITY", **{**FA, "annuity_wrapper": "qualified"})
    spec = convert(data)[1][0]
    assert spec["account"] == "TRAD_IRA" and spec["surrender_schedule"][:3] == [0.07, 0.06, 0.05]
    assert spec["free_withdrawal_pct"] == 0.10 and spec["contract_year"] == 3
    assert service.compare_intake({**data, "compare": {"n_draws": 5}})["overall"]
