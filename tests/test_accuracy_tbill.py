"""Out-of-sample accuracy of the T-bill projection (projections/TBill/simulation.py and core/tbill.py).

Fit the AR(1) rate model and the inflation mean on data up to 2025, project 2026, and compare with the 2026
rows of data/TBill.csv (1-year yield) and data/Inflation rate.csv. The 2026 yield is a year-to-date figure in
the file, so it is the best "actual" available.

  python -m pytest tests/test_accuracy_tbill.py -q -s
  python tests/test_accuracy_tbill.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("tbill_simulation", ROOT / "projections" / "TBill" / "simulation.py")
sim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sim)

from core import tbill as core_tbill  # noqa: E402

TARGET = 2026
N_PATHS, SEED = 5000, 42


def _data():
    tb = pd.read_csv(ROOT / "data" / "TBill.csv", parse_dates=["observation_date"])
    tb["year"] = tb["observation_date"].dt.year
    infl = pd.read_csv(ROOT / "data" / "Inflation rate.csv", encoding="utf-8-sig")
    infl["year"] = pd.to_datetime(infl["Date"], format="%m/%d/%Y").dt.year
    return tb, infl


def _run() -> dict:
    tb, infl = _data()
    train_tb, train_infl = tb[tb.year < TARGET].sort_values("year"), infl[infl.year < TARGET]
    assert train_tb.year.max() == TARGET - 1 and train_infl.year.max() == TARGET - 1
    rates = train_tb["DGS1"].to_numpy() / 100
    inflation = train_infl["Value"].mean() / 100
    mu, phi, sigma = sim.fit_ar1(rates)

    # Year 0 of the model is the latest observed year (2025), so 2026 is the next step of the same process.
    det = sim.simulate_rates(rates[-1], mu, phi, 0.0, 2, 1, np.random.default_rng(SEED))[0, 1]
    noisy = sim.simulate_rates(rates[-1], mu, phi, sigma, 2, N_PATHS, np.random.default_rng(SEED))[:, 1]
    real_det = (det - inflation) / (1 + inflation)
    real_paths = (noisy - inflation) / (1 + inflation)

    act_rate = float(tb.loc[tb.year == TARGET, "DGS1"].iloc[0]) / 100
    act_infl = float(infl.loc[infl.year == TARGET, "Value"].iloc[0]) / 100
    act_real = (act_rate - act_infl) / (1 + act_infl)
    persistence = float(rates[-1])  # naive benchmark: next year equals this year

    with tempfile.TemporaryDirectory() as tmp:  # the app's model (core/tbill.py) fitted on the same 2025-and-before file
        path = Path(tmp) / "TBill.csv"
        train_tb[["observation_date", "DGS1"]].to_csv(path, index=False)
        years, app_rates, app_mu, app_phi, app_sigma = core_tbill.model(path)
    return dict(mu=mu, phi=phi, sigma=sigma, inflation=inflation, det=det, noisy=noisy, real_det=real_det,
                real_paths=real_paths, act_rate=act_rate, act_infl=act_infl, act_real=act_real,
                persistence=persistence, app=(years, app_rates, app_mu, app_phi, app_sigma),
                price_det=100 * (1 + real_det), price_act=100 * (1 + act_real))


@pytest.fixture(scope="module")
def r():
    return _run()


def report(r: dict) -> None:
    pct = lambda x: f"{x * 100:6.2f}%"
    print(f"\nT-bill: AR(1) fitted on 1962-2025: mu {pct(r['mu'])} phi {r['phi']:.3f} sigma {pct(r['sigma'])}")
    rows = [("nominal 1Y rate", r["det"], r["act_rate"]), ("inflation", r["inflation"], r["act_infl"]),
            ("real growth", r["real_det"], r["act_real"])]
    for name, proj, act in rows:
        print(f"{name:16} projected {pct(proj)} | actual {pct(act)} | error {(proj - act) * 100:+.2f} pts")
    lo, hi = np.percentile(r["noisy"], [5, 95])
    print(f"simulated 5-95% band for the 2026 rate: {pct(lo)} to {pct(hi)} (actual {pct(r['act_rate'])})")
    print(f"price index (2025 = 100): projected {r['price_det']:.2f} | actual {r['price_act']:.2f}")
    print(f"naive 'same as last year' rate error: {(r['persistence'] - r['act_rate']) * 100:+.2f} pts")


def test_rate_forecast_within_one_point(r):
    assert abs(r["det"] - r["act_rate"]) < 0.01


def test_not_worse_than_naive_persistence_by_much(r):
    assert abs(r["det"] - r["act_rate"]) <= abs(r["persistence"] - r["act_rate"]) + 0.005


def test_actual_rate_inside_simulated_band(r):
    lo, hi = np.percentile(r["noisy"], [5, 95])
    assert lo <= r["act_rate"] <= hi


def test_inflation_assumption_within_two_points(r):
    assert abs(r["inflation"] - r["act_infl"]) < 0.02


def test_real_growth_and_price_index_close(r):
    assert abs(r["real_det"] - r["act_real"]) < 0.025
    assert abs(r["price_det"] / r["price_act"] - 1) < 0.025
    lo, hi = np.percentile(r["real_paths"], [5, 95])
    assert lo <= r["act_real"] <= hi


def test_app_model_matches_projection_script(r):
    _, _, mu, phi, sigma = r["app"]
    assert (mu, phi, sigma) == pytest.approx((r["mu"], r["phi"], r["sigma"]), rel=1e-6)


if __name__ == "__main__":
    report(_run())
