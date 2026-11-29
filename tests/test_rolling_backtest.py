"""The rolling backtest: a window of N years slid across the shared history, the windows averaged."""
import json
from datetime import date
from pathlib import Path

import pytest

from backtest import engine
from backtest.engine import Holding, Sleeve, rolling_windows, run_backtest
from server import service
from test_backtest import END, START, ControlledMarket

ROOT = Path(__file__).resolve().parents[1]


def sleeve(cost_basis=None, exit_charge=0.0):
    old = Holding("TEST_ASSET", 100_000, ticker="KEEP", cost_basis=cost_basis, exit_charge=exit_charge)
    return Sleeve("a", old, Holding("TEST_ASSET", 100_000, ticker="SWITCH"), "LIQUIDATE_AND_REBUY")


def rolling(years, step=12, market=None, **kw):
    return run_backtest([sleeve(**kw)], market or ControlledMarket(), START, END, current_age=50, retirement_age=65,
                        rolling_years=years, rolling_step_months=step).rolling


def test_a_one_year_test_on_ten_years_of_history_gives_ten_yearly_windows():
    r = rolling(1)
    assert r["count"] == 10 and r["independent"] == 10 and r["years"] == 1 and r["step_months"] == 12
    assert r["first_start"] == "2016-01-04" and r["last_end"] == "2025-12-31"
    assert [w["start"][:4] for w in r["windows"]] == [str(y) for y in range(2016, 2026)]
    for w in r["windows"]:                                                     # every window is one year long
        assert 355 <= (date.fromisoformat(w["end"]) - date.fromisoformat(w["start"])).days <= 372   # a few days of weekend slack


def test_longer_windows_slide_and_overlap_and_a_shorter_step_gives_more_of_them():
    assert [rolling(n)["count"] for n in (1, 3, 5, 10)] == [10, 8, 6, 1]
    assert rolling(3)["independent"] == 3 and rolling(10)["independent"] == 1
    monthly = rolling(1, step=1)
    assert 100 <= monthly["count"] <= 110 and monthly["independent"] == 10


def test_the_average_is_the_average_of_the_windows():
    r = rolling(3)
    ends = [w["PI"]["ending_value"] for w in r["windows"]]
    assert r["strategies"]["PI"]["ending_value"]["mean"] == pytest.approx(sum(ends) / len(ends))
    assert r["strategies"]["PI"]["ending_value"]["min"] == min(ends) and r["strategies"]["PI"]["ending_value"]["max"] == max(ends)
    gaps = [w["PI"]["ending_value"] - w["CI"]["ending_value"] for w in r["windows"]]
    assert r["pi_minus_ci"]["ending_value"]["mean"] == pytest.approx(sum(gaps) / len(gaps))
    assert r["pi_beats_ci_share"] == sum(g > 0 for g in gaps) / len(gaps)


def test_steady_growth_gives_the_same_answer_in_every_window():
    r = rolling(1)                                                             # KEEP grows 4% a year, SWITCH 12%
    assert r["strategies"]["CI"]["cagr"]["mean"] == pytest.approx(0.04, abs=0.002)
    assert r["strategies"]["PI"]["cagr"]["mean"] == pytest.approx(0.12, abs=0.002)
    assert r["strategies"]["PI"]["cagr"]["max"] - r["strategies"]["PI"]["cagr"]["min"] < 0.005
    assert r["pi_beats_ci_share"] == 1.0 and r["approved_share"] == 1.0


def test_each_window_pays_the_day_one_cost_at_its_own_start():
    free = rolling(1)
    costly = rolling(1, cost_basis=20_000, exit_charge=0.05)                   # 80,000 of gain taxed + 5% exit charge
    for a, b in zip(free["windows"], costly["windows"]):
        assert b["PI"]["ending_value"] < a["PI"]["ending_value"] - 5_000      # the cost is in every window
        assert b["CI"]["ending_value"] == pytest.approx(a["CI"]["ending_value"])   # the current portfolio pays nothing
    assert costly["pi_minus_ci"]["ending_value"]["mean"] < free["pi_minus_ci"]["ending_value"]["mean"]


def test_a_shock_shows_in_the_windows_it_falls_in_not_in_the_average_window():
    r = rolling(1, market=ControlledMarket(volatile=True))                    # one day's drop of 35% in SWITCH, early in 2016
    drawdowns = [w["PI"]["max_drawdown"] for w in r["windows"]]
    assert drawdowns[0] > 0.30 and max(drawdowns[1:]) < 0.05
    assert r["strategies"]["PI"]["max_drawdown"]["max"] == pytest.approx(drawdowns[0])
    assert r["strategies"]["PI"]["max_drawdown"]["median"] < 0.05 < r["strategies"]["PI"]["max_drawdown"]["max"]


def test_a_period_longer_than_the_history_says_so_instead_of_failing():
    r = rolling(20)
    assert isinstance(r, str) and "Only 10.0 years of shared history" in r and "20-year window" in r


def test_too_many_windows_are_thinned_evenly(monkeypatch):
    monkeypatch.setattr(engine, "ROLLING_MAX_WINDOWS", 6)
    r = rolling(1, step=1)
    assert r["count"] == 6 and r["thinned"] is True
    starts = [w["start"] for w in r["windows"]]
    assert starts[0] == "2016-01-04" and starts[-1] >= "2024-12-01"            # spread over the whole history
    assert rolling(5)["thinned"] is False and rolling(5)["count"] == 6        # at or under the cap: nothing is dropped
    assert rolling_windows([date(2016, 1, 1), date(2016, 6, 1)], 1, 12) == []  # a history shorter than the period: none


def test_bad_period_settings_are_refused():
    for years in (0, 51, True, 2.5, "3"):
        with pytest.raises(ValueError, match="rolling_years"):
            run_backtest([sleeve()], ControlledMarket(), START, END, current_age=50, retirement_age=65, rolling_years=years)
    for step in (0, 61, True, 1.5):
        with pytest.raises(ValueError, match="rolling_step_months"):
            run_backtest([sleeve()], ControlledMarket(), START, END, current_age=50, retirement_age=65,
                         rolling_years=1, rolling_step_months=step)
    plain = run_backtest([sleeve()], ControlledMarket(), START, END, current_age=50, retirement_age=65)
    assert plain.rolling is None                                               # nothing changes without the option


def intake():
    return json.loads((ROOT / "data" / "sample_inputs" / "p102_mid_career.json").read_text())


def test_the_api_returns_the_rolling_summary_for_each_proposal_and_validates_the_options():
    out = service.analyze({**intake(), "options": {"backtest_years": 1, "rolling_step_months": 12}})
    assert out["status"] == "ok" and len(out["series"]) == 2
    for row in out["series"]:
        r = row["rolling"]
        assert r["years"] == 1 and r["count"] >= 8 and set(r["strategies"]) == {"CI", "PI", "RI"}
        assert r["windows"][0]["PI"]["ending_value"] > 0 and "1y" not in r
    assert any(n.startswith("Rolling backtest: a 1-year window") and "not independent" in n for n in out["notes"])
    assert "rolling" not in service.analyze(intake())["series"][0]                  # the standard run is unchanged
    for bad in ({"backtest_years": 0}, {"backtest_years": 60}, {"backtest_years": 1.5}, {"backtest_years": True},
                {"backtest_years": 1, "rolling_step_months": 0}, {"rolling_step_months": 100}):
        with pytest.raises(ValueError):
            service.analyze({**intake(), "options": bad})
    long = service.analyze({**intake(), "options": {"backtest_years": 40}})["series"][0]["rolling"]
    assert "unavailable" in long and "no 40-year window fits" in long["unavailable"]
