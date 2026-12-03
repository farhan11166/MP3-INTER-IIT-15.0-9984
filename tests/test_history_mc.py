"""Monte Carlo from real history: each asset keeps its own spread, crashes are shared, means are precision-weighted."""
import random
import statistics
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "projections" / "new"))

from server import history_mc as H  # noqa: E402

BASE = {"EQUITY": 0.055, "BOND": 0.0, "CASH": 0.03, "REAL_ESTATE": 0.03, "GOLD": 0.03, "CRYPTO": 0.04}


def test_histories_load_with_full_years_only():
    for key in ("EQUITY", "BOND", "CASH", "REAL_ESTATE", "GOLD"):
        data = H.load(key)
        assert data is not None and len(data["years"]) >= 50, key
        assert max(data["years"]) < __import__("datetime").date.today().year      # no unfinished year
    equity = H.load("EQUITY")
    assert equity["years"][0] <= 1875 and -0.45 < equity["returns"].min() < -0.35   # 1931 is in it


def test_the_window_is_the_same_whatever_is_asked_for():
    a = H.HistoryModel({"EQUITY"}, BASE).window
    b = H.HistoryModel({"EQUITY", "BOND", "GOLD", "STOCK:AAPL"}, BASE).window
    assert a == b == H.shared_window() and a[0] == 1972 and len(a) >= 50


def test_long_histories_keep_their_mean_and_short_noisy_ones_lean_on_the_scenario():
    d = H.HistoryModel({"EQUITY", "CRYPTO:BTC"}, BASE).describe({"rates": BASE})["assets"]
    assert d["EQUITY"]["weight_on_history"] > 0.9 and abs(d["EQUITY"]["mean_used"] - d["EQUITY"]["history_mean"]) < 0.005
    assert d["CRYPTO:BTC"]["weight_on_history"] < 0.1 and d["CRYPTO:BTC"]["mean_used"] < 0.10 < d["CRYPTO:BTC"]["history_mean"]
    assert d["CRYPTO:BTC"]["volatility"] > 5 * d["EQUITY"]["volatility"]          # the spread is the data's own


def test_paths_keep_each_assets_spread_and_crashes_are_shared():
    model = H.HistoryModel({"EQUITY", "BOND", "CASH", "GOLD", "REAL_ESTATE"}, BASE)
    draw = model.sampler({"rates": BASE})
    rng, eq, bond, reit, gold = random.Random(3), [], [], [], []
    for _ in range(400):
        paths, _ = draw(rng, 30)
        eq += paths["EQUITY"]; bond += paths["BOND"]; reit += paths["REAL_ESTATE"]; gold += paths["GOLD"]
    assert statistics.pstdev(eq) > 2 * statistics.pstdev(bond) > 0                  # stocks swing more than bonds
    assert np.corrcoef(eq, reit)[0, 1] > 0.4                                         # REITs fall with stocks
    assert min(eq) < -0.3 and min(bond) > -0.25                                      # real crash years appear


def test_bear_and_bull_move_the_mean_by_their_distance_from_base():
    model = H.HistoryModel({"EQUITY"}, BASE)
    mean = lambda rates: model.describe({"rates": rates})["assets"]["EQUITY"]["mean_used"]  # noqa: E731
    bear, base, bull = (mean({**BASE, "EQUITY": r}) for r in (0.02, 0.055, 0.085))
    assert bear < base < bull and (1 + base) / (1 + bear) == pytest.approx(1.055 / 1.02, rel=1e-6)


def test_holdings_map_to_their_history_and_contracts_do_not():
    keys = H.keys_for([{"asset_type": "STOCK", "name": "aapl"}, {"asset_type": "ETF", "name": "SP500_INDEX"},
                       {"asset_type": "BOND_FUND"}, {"asset_type": "FIXED_ANNUITY"}, {"asset_type": "CD"}])
    assert keys == {"EQUITY", "STOCK:AAPL", "BOND"}


def test_the_engine_uses_a_stocks_own_path_and_falls_back_to_the_class():
    from assets import normalise, scenario_rate
    stock = normalise({"id": "s", "asset_type": "STOCK", "name": "AAPL", "value": 1})
    other = normalise({"id": "o", "asset_type": "STOCK", "name": "ZZZZ", "value": 1})
    scenario = {"rates": BASE, "paths": {"EQUITY": [0.01, 0.02], "STOCK:AAPL": [0.30, -0.20]}}
    assert scenario_rate(stock, scenario, 1) == pytest.approx(-0.20) and scenario_rate(other, scenario, 1) == pytest.approx(0.02)


def test_different_assets_now_get_different_spreads_in_the_comparison():
    from scenarios import monte_carlo_options
    client = {"current_age": 60, "retirement_age": 60, "annual_income_need": 1e-4, "eval_ages": [70, 80, 90],
              "filing_status": "SINGLE", "state": "", "inflation": 0.0}

    def spread(asset_type, name):
        cur = [{"id": "a", "name": name, "asset_type": asset_type, "account": "ROTH_IRA", "value": 100000}]
        model = H.HistoryModel(H.keys_for(cur), BASE)
        out = monte_carlo_options(client, cur, {"x": [{"id": "a", "keep": "a"}]}, {"name": "Base", "rates": BASE},
                                  n_draws=150, seed=3, sampler=model.sampler({"rates": BASE}))
        w = out["CI"]["ages"][90]
        return w["p90"] / w["p10"]
    bonds, index, stock = spread("BOND_FUND", "Bonds"), spread("ETF", "SP500_INDEX"), spread("STOCK", "AAPL")
    assert 1.0 < bonds < index < stock      # bonds are no longer a straight line, and one stock is riskier than the index


def test_paths_grow_at_the_mean_the_model_reports():
    """The window (1972 on) has a higher average than the 154-year history; paths must still grow at the mean used."""
    import math
    model = H.HistoryModel({"EQUITY", "BOND", "REAL_ESTATE"}, BASE)
    draw, rng = model.sampler({"rates": BASE}), random.Random(5)
    described = model.describe({"rates": BASE})["assets"]
    logs = {k: [] for k in ("EQUITY", "BOND", "REAL_ESTATE")}
    for _ in range(3000):
        paths, _ = draw(rng, 30)
        for key in logs:
            back = H.ASSUMED_YIELD.get(key, 0.0)
            logs[key].append(sum(math.log1p(v + back) for v in paths[key]) / 30)
    for key, values in logs.items():
        assert math.expm1(statistics.fmean(values)) == pytest.approx(described[key]["mean_used"], abs=0.004), key


def test_short_histories_have_their_spread_shrunk_toward_the_class_prior():
    """Bitcoin's 13 years (one of them +5,286%) must not be replayed at full size for 40 years; 154 years of stocks keep theirs."""
    import math
    model = H.HistoryModel({"EQUITY", "CRYPTO:BTC", "STOCK:AAPL"}, BASE)
    d = model.describe({"rates": BASE})["assets"]
    assert d["EQUITY"]["log_volatility_used"] == pytest.approx(d["EQUITY"]["log_volatility_own"], rel=0.05)
    assert d["CRYPTO:BTC"]["log_volatility_used"] < 0.5 * d["CRYPTO:BTC"]["log_volatility_own"]
    assert H.PRIOR_VOL["STOCK"] < d["STOCK:AAPL"]["log_volatility_used"] < d["STOCK:AAPL"]["log_volatility_own"]
    draw, rng = model.sampler({"rates": BASE}), random.Random(2)
    totals = []
    for _ in range(2000):
        paths, _ = draw(rng, 30)
        totals.append(sum(math.log1p(v) for v in paths["CRYPTO:BTC"]))
    p10, p90 = np.percentile(totals, [10, 90])
    assert math.exp(p90 - p10) < 1e5          # wide, as crypto is, but no longer tens of millions
    biggest = max(v for p in [draw(rng, 30)[0]["CRYPTO:BTC"] for _ in range(300)] for v in p)   # paths are simple returns
    assert 1.0 < biggest < 8.0                 # big years still happen (+100% or more), the +5,286% one does not
