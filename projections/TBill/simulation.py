"""T-Bill real-growth projection, 2026-2050 (AR(1) trend model + Monte Carlo).

real = (nominal - inflation) / (1 + inflation)
  - inflation: mean of all annual rates in data/Inflation rate.csv, held constant
  - nominal:   AR(1) fitted on annual 1Y T-Bill rates (data/TBill.csv):
               r[t+1] = mu + phi*(r[t]-mu) + eps,  eps ~ N(0, sigma)
               started from the latest observed rate, floored at 0
Price index starts at 100 in the base year and compounds at the real rate.
Outputs projections/TBill/tbill_projection.csv: deterministic path (no shocks)
plus median / 10th / 90th percentile across N_PATHS simulated paths.
"""
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
START_YEAR, END_YEAR, BASE_PRICE = 2026, 2050, 100.0
N_PATHS, SEED = 1000, 42


def load_inputs():
    infl = pd.read_csv(ROOT / "data" / "Inflation rate.csv", encoding="utf-8-sig")
    inflation = infl["Value"].mean() / 100
    tb = pd.read_csv(ROOT / "data" / "TBill.csv", parse_dates=["observation_date"])
    rates = tb.sort_values("observation_date")["DGS1"].to_numpy() / 100
    return rates, inflation


def fit_ar1(rates):
    """OLS of r[t+1] on r[t]: returns mu (long-run mean), phi, sigma."""
    x, y = rates[:-1], rates[1:]
    phi, c = np.polyfit(x, y, 1)
    phi = min(phi, 0.999)                      # keep stationary
    mu = c / (1 - phi)
    sigma = np.std(y - (c + phi * x), ddof=2)
    return mu, phi, sigma


def simulate_rates(r0, mu, phi, sigma, n_years, n_paths, rng):
    r = np.empty((n_paths, n_years))
    r[:, 0] = r0
    for t in range(1, n_years):
        shock = rng.normal(0, sigma, n_paths)
        r[:, t] = np.maximum(mu + phi * (r[:, t - 1] - mu) + shock, 0.0)
    return r


def to_price(nominal, inflation):
    real = (nominal - inflation) / (1 + inflation)
    growth = np.concatenate([np.ones_like(real[..., :1]), 1 + real[..., 1:]], axis=-1)
    return real, BASE_PRICE * np.cumprod(growth, axis=-1)


def project():
    rates, inflation = load_inputs()
    mu, phi, sigma = fit_ar1(rates)
    years = np.arange(START_YEAR, END_YEAR + 1)
    n = len(years)

    det = simulate_rates(rates[-1], mu, phi, 0.0, n, 1, np.random.default_rng(SEED))[0]
    real_det, price_det = to_price(det, inflation)

    sim = simulate_rates(rates[-1], mu, phi, sigma, n, N_PATHS, np.random.default_rng(SEED))
    _, price_sim = to_price(sim, inflation)
    p10, p50, p90 = np.percentile(price_sim, [10, 50, 90], axis=0)

    df = pd.DataFrame({
        "year": years,
        "nominal_rate_%": det * 100,
        "inflation_rate_%": inflation * 100,
        "real_growth_rate_%": real_det * 100,
        "projected_price": price_det,
        "sim_price_p10": p10, "sim_price_median": p50, "sim_price_p90": p90,
        "sim_nominal_median_%": np.median(sim, axis=0) * 100,
    })
    return df, (mu, phi, sigma)


if __name__ == "__main__":
    df, (mu, phi, sigma) = project()
    out = Path(__file__).with_name("tbill_projection.csv")
    df.to_csv(out, index=False)
    print(f"AR(1): long-run mean={mu:.2%} phi={phi:.3f} sigma={sigma:.2%} | "
          f"inflation(avg)={df['inflation_rate_%'][0]:.2f}% | {N_PATHS} paths")
    print(df.round(2).to_string(index=False))
    print(f"Saved to {out}")
