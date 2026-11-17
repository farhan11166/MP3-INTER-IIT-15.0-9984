"""Project 49 Fama-French industry returns to 2050 (stock-proxy framework).

Ri - Rf = alpha_i + b_M*(Mkt-RF) + b_SMB*SMB + b_HML*HML   (error term ignored)

Framework
  1. OLS of each industry's excess return on the 3 factors (alpha + betas stored).
  2. Explicit forecast = 60 months: RF + alpha + beta*factor premia.
  3. Alpha fades linearly to exactly 0 after the explicit period.
  4. After the explicit period returns merge linearly into the market (S&P 500 proxy
     = RF + Mkt-RF) over MERGE_MONTHS.
  5. Concentration penalty: synthetic idiosyncratic volatility, constant for the
     whole forecast (stock-specific proxy), on top of bootstrapped factor paths.

Outputs (this folder):
  industry_projection.csv  - expected monthly return (%) per industry, 2026-10..2050-12
  industry_price_index.csv - simulated stock-proxy index (start 100): p5/p50/p95/mean
  industry_regression.csv  - alpha / betas / R^2 per industry (latest fit)
Run: python simulation.py
"""
from pathlib import Path
import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parents[2] / "data"
OUT = Path(__file__).resolve().parent
END = "2050-12"
EXPLICIT_MONTHS = 60       # 5-year explicit forecast period, counted from forecast start
ALPHA_FADE_MONTHS = 60     # alpha fades linearly to exactly 0 over this many months afterwards
MERGE_MONTHS = 60          # after the explicit period, weight moves 0 -> 1 toward market returns
RF_WINDOW = 12             # months averaged for projected risk-free rate
CONC_VOL_ANNUAL = 0.20     # concentration penalty: synthetic idiosyncratic vol (annual), persists
N_SIMS = 1000
SEED = 42
FACTORS = ["Mkt-RF", "SMB", "HML"]


def load_factors():
    df = pd.read_csv(DATA / "F-F_Research_Data_Factors.csv", skiprows=4, index_col=0,
                     skipinitialspace=True, on_bad_lines="skip")
    df.index = pd.to_numeric(df.index.astype(str).str.strip(), errors="coerce")
    df = df[(df.index > 190000) & (df.index < 300000)]          # monthly rows only
    df.index = pd.PeriodIndex(df.index.astype(int).astype(str), freq="M")
    return df.astype(float)[FACTORS + ["RF"]]


def load_industries():
    """First block of the file = average value-weighted monthly returns."""
    lines = (DATA / "49_Industry_Portfolios.csv").read_text().splitlines()
    start = next(i for i, l in enumerate(lines) if "Value Weighted Returns -- Monthly" in l)
    header = [c.strip() for c in lines[start + 1].split(",")[1:]]
    rows = []
    for l in lines[start + 2:]:
        p = l.split(",")
        if not p[0].strip().isdigit():
            break
        rows.append(p)
    df = pd.DataFrame(rows).set_index(0)
    df.columns = header
    df.index = pd.PeriodIndex(df.index.str.strip(), freq="M")
    df = df.astype(float)
    return df.where(df > -99)                                    # -99.99 / -999 = missing


def fit(fac, ind):
    """Per-industry OLS of (Ri - Rf) on the 3 factors."""
    X = np.column_stack([np.ones(len(fac)), fac[FACTORS].values])
    reg = {}
    for c in ind.columns:
        y = (ind[c] - fac["RF"]).values
        m = ~np.isnan(y)
        if m.sum() < 36:
            reg[c] = dict(alpha=np.nan, beta_mkt=np.nan, beta_smb=np.nan, beta_hml=np.nan,
                          r2=np.nan, n_obs=int(m.sum()))
            continue
        coef, *_ = np.linalg.lstsq(X[m], y[m], rcond=None)
        res = y[m] - X[m] @ coef
        reg[c] = dict(alpha=coef[0], beta_mkt=coef[1], beta_smb=coef[2], beta_hml=coef[3],
                      r2=1 - res.var() / y[m].var(), n_obs=int(m.sum()))
    reg = pd.DataFrame(reg).T
    reg.index.name = "industry"
    return reg


def weights(n):
    """Alpha weight (1 -> 0) and market-merge weight (0 -> 1) for forecast months 1..n."""
    k = np.maximum(np.arange(n) + 1 - EXPLICIT_MONTHS, 0)       # months since explicit period ended
    return np.clip(1 - k / ALPHA_FADE_MONTHS, 0, 1), np.clip(k / MERGE_MONTHS, 0, 1)


def expected_path(reg, fac, n):
    """Deterministic expected monthly returns (%), shape (n, industries)."""
    fmean = fac[FACTORS].mean().values
    rf = fac["RF"].tail(RF_WINDOW).mean()
    wa, wm = weights(n)
    B = reg[["beta_mkt", "beta_smb", "beta_hml"]].values
    ind = rf + reg["alpha"].values[None, :] * wa[:, None] + (B @ fmean)[None, :]
    mkt = rf + fmean[0]
    return (1 - wm[:, None]) * ind + wm[:, None] * mkt


def simulate(reg, fac, n):
    """Bootstrap factor months + persistent concentration-penalty shock -> index paths."""
    rng = np.random.default_rng(SEED)
    rf = fac["RF"].tail(RF_WINDOW).mean()
    wa, wm = weights(n)
    B = reg[["beta_mkt", "beta_smb", "beta_hml"]].values
    F = fac[FACTORS].values[rng.integers(0, len(fac), (N_SIMS, n))]          # (S, T, 3)
    ind = rf + reg["alpha"].values[None, None, :] * wa[None, :, None] + F @ B.T
    mkt = rf + F[:, :, [0]]
    r = (1 - wm[None, :, None]) * ind + wm[None, :, None] * mkt
    r = r + rng.normal(0, CONC_VOL_ANNUAL / np.sqrt(12) * 100, r.shape)      # same vol every month
    return 100 * np.cumprod(1 + np.clip(r, -99, None) / 100, axis=1)


def main():
    fac, ind = load_factors(), load_industries()
    idx = fac.index.intersection(ind.index)
    fac, ind = fac.loc[idx], ind.loc[idx]

    reg = fit(fac, ind)
    reg.to_csv(OUT / "industry_regression.csv", float_format="%.5f")

    future = pd.period_range(fac.index[-1] + 1, END, freq="M")
    labels = future.strftime("%Y-%m")
    exp = pd.DataFrame(expected_path(reg, fac, len(future)), index=labels, columns=reg.index)
    exp.index.name = "month"
    exp.to_csv(OUT / "industry_projection.csv", float_format="%.4f")

    paths = simulate(reg, fac, len(future))                                   # (S, T, 49)
    q = np.percentile(paths, [5, 50, 95], axis=0)
    long = pd.DataFrame({
        "month": np.tile(labels, len(reg)), "industry": np.repeat(reg.index, len(labels)),
        "p5": q[0].T.ravel(), "p50": q[1].T.ravel(), "p95": q[2].T.ravel(),
        "mean": paths.mean(axis=0).T.ravel()})
    long.to_csv(OUT / "industry_price_index.csv", index=False, float_format="%.2f")

    print(f"Fit {len(reg)} industries on {len(idx)} months; projected {labels[0]}..{labels[-1]}")
    print(f"Explicit period ends {labels[EXPLICIT_MONTHS-1]}; alpha = 0 from "
          f"{labels[EXPLICIT_MONTHS+ALPHA_FADE_MONTHS-1]}; fully merged with market from "
          f"{labels[EXPLICIT_MONTHS+MERGE_MONTHS-1]}")


if __name__ == "__main__":
    main()
