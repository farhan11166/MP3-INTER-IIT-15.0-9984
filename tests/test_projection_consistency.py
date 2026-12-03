"""Keeps core/asset_projection.py (used by the server) in step with projections/S&P500/sp_projection."""
import csv
import inspect
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from core import asset_projection as core

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = ROOT / "projections" / "S&P500"
BASELINE = PACKAGE_DIR / "baseline"
CSV_PATH = ROOT / "data" / "S&P_500_Historical_Data.csv"


@pytest.fixture(scope="module")
def sp():
    """The research package's calendar and config (needs pandas); skipped if it cannot be imported."""
    pytest.importorskip("pandas")
    sys.path.insert(0, str(PACKAGE_DIR))
    try:
        from sp_projection import config, trading_calendar
    except ImportError as error:
        pytest.skip(f"sp_projection not importable here: {error}")
    finally:
        sys.path.remove(str(PACKAGE_DIR))
    return config, trading_calendar


# ----------------------------- is the last month finished? ---------------------------------
CASES = [  # (last data date, is the month complete?)
    (date(2026, 10, 30), True),   # Friday; 31 Oct is a Saturday
    (date(2026, 11, 11), False),  # Wednesday, mid-month
    (date(2026, 11, 27), False),  # Friday; Monday 30 Nov is a trading day
    (date(2027, 3, 29), False),   # Monday; the old "+3 days" rule called March finished
    (date(2027, 4, 29), False),   # Thursday; Friday 30 Apr is still to come
    (date(2026, 12, 31), True),   # calendar month-end
    # Known limitation: holidays are ignored, so a finished month is dropped when its last weekday
    # is a market holiday. It costs one return out of about 440.
    (date(2027, 5, 28), False),   # Friday; Monday 31 May is Memorial Day
    (date(2018, 3, 29), False),   # Thursday; Friday 30 Mar was Good Friday
]


@pytest.mark.parametrize("last,complete", CASES)
def test_month_completeness_rule(last, complete):
    assert core.month_is_complete(last) is complete


def test_never_keeps_an_unfinished_month_and_rarely_drops_a_finished_one(sp):
    """Against the package's NYSE calendar, over every possible last date from 1990 to 2030."""
    _, calendar = sp
    start, end = date(1990, 1, 1), date(2030, 12, 31)
    sessions = {ts.date() for ts in calendar.nyse_sessions(start, end, "fallback")[0]}
    kept_unfinished, dropped_finished, total = [], [], 0
    for i in range((end - start).days + 1):
        day = start + timedelta(days=i)
        if day not in sessions:
            continue
        total += 1
        remaining = [day + timedelta(days=k) for k in range(1, 32) if (day + timedelta(days=k)).month == day.month]
        truly_complete = not any(d in sessions for d in remaining)
        mine = core.month_is_complete(day)
        if mine and not truly_complete:
            kept_unfinished.append(day)
        if truly_complete and not mine:
            dropped_finished.append(day)
    assert kept_unfinished == []
    assert len(dropped_finished) / total < 0.005, (len(dropped_finished), total)


def test_loader_drops_an_unfinished_month_and_keeps_a_finished_one(tmp_path):
    path = tmp_path / "sp.csv"

    def months_for(*rows):
        path.write_text('"Date","Price"\n' + "".join(f'"{d}","{p}"\n' for d, p in rows))
        return core.load_sp500_monthly(path)[0]

    assert months_for(("04/01/2027", 1000), ("04/30/2027", 1010), ("05/12/2027", 1030)) == ["2027-04"]  # mid-May
    assert months_for(("03/01/2027", 990), ("03/31/2027", 1000), ("04/29/2027", 1010)) == ["2027-03"]  # Thu 29 Apr
    assert months_for(("09/01/2026", 990), ("09/30/2026", 1000), ("10/30/2026", 1010)) == ["2026-09", "2026-10"]


# ----------------------------- scenario and method defaults -------------------------------
def test_scenario_targets_and_defaults_match_the_research_package(sp):
    config, _ = sp
    defaults = config.DEFAULTS
    assert dict(core.SCENARIOS) == {s["key"]: s["target"] for s in defaults["scenarios"]}
    assert core.MEAN_BLOCK == defaults["mean_block"]
    build = inspect.signature(core.build_market).parameters
    assert build["seed"].default == defaults["seed"]
    assert build["mean_uncertainty"].default is defaults["mean_uncertainty"]


# ----------------------------- the numbers --------------------------------------------------
def _baseline_matches_the_csv():
    """The baseline was run on one version of the S&P file; compare only while that file is unchanged."""
    recorded = re.search(r"-> (\d{4}-\d{2}-\d{2})", (BASELINE / "stdout.txt").read_text(encoding="utf-8"))
    with open(CSV_PATH, newline="", encoding="utf-8-sig") as stream:
        last = max(__import__("datetime").datetime.strptime(r["Date"], "%m/%d/%Y") for r in csv.DictReader(stream))
    return bool(recorded) and recorded.group(1) == last.strftime("%Y-%m-%d")


def test_core_reproduces_the_research_packages_baseline_percentiles():
    if not _baseline_matches_the_csv():
        pytest.skip("The S&P CSV changed since the baseline was produced; regenerate the baseline.")
    months, log_returns = core.load_sp500_monthly()
    assert len(log_returns) == 442 and months[-1] == "2026-10"  # the baseline's stated sample
    with open(BASELINE / "sp500_future_prices.csv", newline="", encoding="utf-8") as stream:
        start = float(next(csv.DictReader(stream))["p50"])
    with open(BASELINE / "projection_percentiles.csv", newline="", encoding="utf-8") as stream:
        rows = [r for r in csv.DictReader(stream) if r["horizon_years"] == "20"]
    assert len(rows) == 3
    for row in rows:
        scenario = next(key for key in core.SCENARIOS if key in row["scenario"].lower())
        market = core.build_market(log_returns, 20, scenario=scenario, n_paths=10_000, seed=7)
        final = core.project(market, "EQUITY_ETF", start).paths[:, -1]
        for q in (5, 50, 95):
            assert np.percentile(final, q) == pytest.approx(float(row[f"level_p{q}"]), rel=1e-4), (scenario, q)
        assert float((final < start).mean()) == pytest.approx(float(row["prob_below_start"]), abs=1e-3)


def test_run_options_gives_exactly_what_run_gives_for_each_option():
    import json
    from pathlib import Path
    run, run_options = _engine().run, _engine().run_options
    data = json.loads((Path(__file__).resolve().parents[1] / "projections" / "new" / "sample_input.json").read_text())
    first = data["proposed_portfolio"]
    second = [{"id": "p1", "keep": "h1"}] + [{"id": f"p{i}", "keep": f"h{i}"} for i in range(2, 8)]
    both = run_options(data["client"], data["current_portfolio"], {"a": first, "b": second}, data["scenarios"])
    for name, plan in (("a", first), ("b", second)):
        assert both[name] == run(data["client"], data["current_portfolio"], plan, data["scenarios"])
    assert both["a"]["scenarios"][0]["strategies"]["CI"] is both["b"]["scenarios"][0]["strategies"]["CI"]  # shared, not recomputed


# --- compounding does not stop at retirement
def _engine():
    sys.path.insert(0, str(ROOT / "projections" / "new"))   # its modules import each other by bare name
    import projection
    return projection


def _ci(client, holdings, rate=0.05):
    P = _engine()
    scenario = {"name": "flat", "rates": {"EQUITY": rate, "CASH": rate, "BOND": rate}, "inflation": client.get("inflation", 0.0)}
    return P.run(client, holdings, [{"id": h["id"], "keep": h["id"]} for h in holdings], [scenario])["scenarios"][0]["strategies"]["CI"]


ROTH = [{"id": "r", "name": "Roth ETF", "asset_type": "ETF", "account": "ROTH_IRA", "value": 1_000_000, "expense_ratio": 0, "income_yield": 0}]
RETIRED = {"current_age": 60, "retirement_age": 60, "eval_ages": [70, 80, 90], "filing_status": "SINGLE", "state": "", "inflation": 0.0}


def test_after_retirement_the_balance_still_grows_by_the_return_less_what_is_withdrawn():
    """$1,000,000 growing 5% with $30,000 taken at the end of each year: end = start * 1.05 - 30,000, to the cent."""
    yearly = _ci({**RETIRED, "annual_income_need": 30000}, ROTH)["yearly"]
    wealth = 1_000_000.0
    for year in yearly:
        wealth = wealth * 1.05 - 30000
        assert year["wealth_end"] == pytest.approx(wealth, abs=0.01)
        assert year["return_after_fees"] == pytest.approx(0.05) and year["withdrawal_rate"] == pytest.approx(30000 / year["wealth_start"])


def test_a_withdrawal_rate_below_the_return_preserves_capital_and_above_it_erodes_it():
    kept = _ci({**RETIRED, "annual_income_need": 30000}, ROTH)["yearly"]       # 3% of the start, 5% growth
    eroded = _ci({**RETIRED, "annual_income_need": 80000}, ROTH)["yearly"]     # 8% of the start, 5% growth
    assert all(y["wealth_end"] > y["wealth_start"] for y in kept)
    assert all(y["wealth_end"] < y["wealth_start"] for y in eroded[:5])
    assert eroded[0]["withdrawal_rate"] > eroded[0]["return_after_fees"] > kept[0]["withdrawal_rate"]


def test_inflation_makes_a_fixed_real_spending_need_outgrow_a_fixed_return():
    """The withdrawal rate rises each year by the inflation rate while the return stays put, so capital is kept for a while and then erodes."""
    yearly = _ci({**RETIRED, "annual_income_need": 60000, "inflation": 0.035}, ROTH, rate=0.068)["yearly"]
    rates = [y["withdrawal_rate"] for y in yearly[:10]]
    assert rates[0] < 0.068 < rates[-1] and rates == sorted(rates)
    assert yearly[0]["wealth_end"] > yearly[0]["wealth_start"] and yearly[9]["wealth_end"] < yearly[9]["wealth_start"]
    assert all(y["growth"] > 0 for y in yearly if y["wealth_start"] > 0)   # growth is never switched off


def test_every_year_balances_for_the_sample_and_the_demo_personas():
    import json
    from pathlib import Path
    P = _engine()
    root = Path(__file__).resolve().parents[1]
    s = json.loads((root / "projections" / "new" / "sample_input.json").read_text())
    for strategy in P.run(s["client"], s["current_portfolio"], s["proposed_portfolio"], s["scenarios"])["scenarios"][1]["strategies"].values():
        for y in strategy["yearly"]:
            assert y["wealth_end"] == pytest.approx(y["wealth_start"] + y["growth"] - y["taken_from_portfolio"], abs=0.01)
