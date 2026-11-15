"""
S&P 500: exploratory visuals + 20-year projection (2026 -> 2046).

Input : Investing.com-style daily CSV (Date, Price, Open, High, Low, Vol., Change %)
Output: 6 PNG charts + 5 CSVs in outputs/:
        sp500_future_prices.csv              monthly projected levels, percentiles per scenario (long)
        sp500_future_prices_wide.csv         all percentiles (p5..p95 + mean) wide by scenario
        sp500_future_prices_median_wide.csv  median level, one column per scenario
        sp500_future_paths_<scenario>.csv    individual simulated paths (for CI/PI engine)
        projection_percentiles.csv           5/10/15/20-year summary table (with Sharpe/MDD)
        calibration_check.csv                walk-forward PIT test (raw vs shrinkage drift)

Method for the projection: stationary block bootstrap (Politis & Romano, 1994) of
historical MONTHLY log returns, with automatic optimal block-length verification
(Patton, Politis, & White, 2009) and exact horizon-median CAGR targeting to eliminate
finite-sample negative skewness bias. Each path also draws its own long-run mean around the
target (parameter uncertainty, SE = monthly vol / sqrt(n months), about 2.4% a year).
Everything is PRICE-ONLY (no dividends).
"""
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mt
from pathlib import Path

# ----------------------------- settings -------------------------------------
BASE_DIR = Path(__file__).resolve().parent
CSV = BASE_DIR / "S&P_500_Historical_Data.csv"
OUT = BASE_DIR / "outputs"
OUT.mkdir(parents=True, exist_ok=True)

SEED = 7
N_PATHS = 10000
HORIZON_YEARS = 20          # 2026 -> 2046
MEAN_BLOCK = 12             # mean bootstrap block length, in months
EXACT_MEDIAN_TARGET = True  # recenter cumulative log-returns so 20y median CAGR == target g
# Parameter uncertainty: the true long-run mean is only known to about sigma / sqrt(n).
# Each simulated path draws its own monthly mean offset ~ N(0, se), se = monthly_vol / sqrt(n_months).
MEAN_UNCERTAINTY = True

# Scenario = target MEDIAN price CAGR. None = resample history with its own drift.
SCENARIOS = {
    "Low drift (3.5% price CAGR)": 0.035,
    "Base drift (5.5% price CAGR)": 0.055,
    "Historical drift (as-is)": None,
}
# Short names used consistently across all future-price CSVs
SLUG = {
    "Low drift (3.5% price CAGR)": "low_3.5pct",
    "Base drift (5.5% price CAGR)": "base_5.5pct",
    "Historical drift (as-is)": "historical",
}
SAVE_PATHS_FOR = "base_5.5pct"   # scenario whose individual paths are exported (None = skip)
N_SAVED_PATHS = 200
BLUE, RED, GREY, GREEN = "#1f4e79", "#c0392b", "#7f8c8d", "#2e8b57"
EVENTS = [  # approximate peak-to-trough windows, for annotation only
    ("Dot-com bust", "2000-03-24", "2002-10-09"),
    ("Global financial crisis", "2007-10-09", "2009-03-09"),
    ("COVID crash", "2020-02-19", "2020-03-23"),
    ("2022 rate hikes", "2022-01-03", "2022-10-12"),
]
plt.rcParams.update({"figure.dpi": 130, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True,
                     "grid.alpha": 0.25, "font.size": 10})


# ----------------------------- helpers & data -------------------------------
def safe_resample_last(series, freq_type="month"):
    """Cross-version pandas resampling ('ME'/'YE' in pandas >=2.2, 'M'/'Y' in older)."""
    aliases = ("ME", "M") if freq_type == "month" else ("YE", "Y")
    for alias in aliases:
        try:
            return series.resample(alias).last()
        except ValueError:
            continue
    raise ValueError(f"Cannot resample with {freq_type}")


def load(path):
    df = pd.read_csv(path)
    df["Date"] = pd.to_datetime(df["Date"], format="%m/%d/%Y")
    for c in ["Price", "Open", "High", "Low"]:
        df[c] = df[c].astype(str).str.replace(",", "").astype(float)
    return df.sort_values("Date").set_index("Date")[["Open", "High", "Low", "Price"]]


def level_fmt(ax, axis="y"):
    f = mt.FuncFormatter(lambda v, _: f"{v:,.0f}")
    (ax.yaxis if axis == "y" else ax.xaxis).set_major_formatter(f)
    (ax.yaxis if axis == "y" else ax.xaxis).set_minor_formatter(mt.NullFormatter())


def estimate_ppw_block_length(r):
    """Data-driven block length diagnostic (Politis & White 2004 / Patton et al. 2009)
    applied to squared returns (volatility clustering persistence)."""
    x = (r - np.mean(r)) ** 2
    n = len(x)
    acfs = [np.corrcoef(x[:-k], x[k:])[0, 1] for k in range(1, 25)]
    rho_sum = sum(max(0.0, a) for a in acfs[:12])
    b_opt = max(1.0, ((2.0 * rho_sum) ** (2.0 / 3.0)) * (n ** (1.0 / 3.0)))
    return b_opt, acfs[0]


df = load(CSV)
px = df["Price"]
ret = px.pct_change().dropna()
dd = px / px.cummax() - 1
years = (px.index[-1] - px.index[0]).days / 365.25
cagr = (px.iloc[-1] / px.iloc[0]) ** (1 / years) - 1
vol = ret.std() * np.sqrt(252)

monthly_all = safe_resample_last(px, "month")
mret_all = monthly_all.pct_change()
mret_all.iloc[0] = monthly_all.iloc[0] / px.iloc[0] - 1

# Full months only for the bootstrap (drop partial last month if not month-end)
monthly = monthly_all.copy()
if px.index[-1].is_month_end is False and px.index[-1] != monthly.index[-1]:
    monthly = monthly.iloc[:-1]

# FIX 1: Preserve January 1990 log return instead of dropping it via .diff().dropna()
lr = np.log(monthly).diff()
lr.iloc[0] = np.log(monthly.iloc[0] / px.iloc[0])
lr = lr.dropna()

b_opt, acf1_sq = estimate_ppw_block_length(lr.values)
hist_monthly_cagr = np.expm1(lr.mean() * 12)

print(f"Rows {len(px):,} | {px.index[0].date()} -> {px.index[-1].date()} | last {px.iloc[-1]:,.2f}")
print(f"Daily Price CAGR {cagr:.2%} | Full-Month Sample CAGR {hist_monthly_cagr:.2%} | "
      f"Annualised Vol {vol:.1%} | Max DD {dd.min():.1%} ({dd.idxmin().date()})")
print(f"Daily Skew {ret.skew():.2f} | Daily Excess Kurtosis {ret.kurt():.1f} | "
      f"Monthly Log-Ret Skew {lr.skew():.2f}")
print(f"Monthly log returns used for bootstrap: {len(lr)} ({lr.index[0].date()} to {lr.index[-1].date()})")
print(f"Patton-Politis-White volatility block diagnostic: ~{b_opt:.1f} months "
      f"(using MEAN_BLOCK={MEAN_BLOCK}m, lag-1 sq-ret ACF={acf1_sq:.2f})")

# ----------------------------- Fig 1: history + drawdown ---------------------
fig, (a1, a2) = plt.subplots(2, 1, figsize=(12, 7.5), sharex=True,
                             gridspec_kw={"height_ratios": [3, 1.4]})
a1.plot(px.index, px, color=BLUE, lw=1.1)
a1.set_yscale("log")
level_fmt(a1)
a1.set_yticks([300, 500, 1000, 2000, 4000, 7000])
a1.set_ylabel("Index level (log scale)")
a1.set_title("S&P 500 price index, 1990 to Nov 2026 (price only, no dividends)", loc="left",
             fontweight="bold")
a1.annotate(f"{px.iloc[-1]:,.0f}", (px.index[-1], px.iloc[-1]), xytext=(-40, 8),
            textcoords="offset points", color=BLUE, fontweight="bold")
a2.fill_between(dd.index, dd * 100, 0, color=RED, alpha=0.55, lw=0)
a2.set_ylabel("Drawdown from peak (%)")
a2.annotate(f"Max {dd.min():.0%}\n{dd.idxmin():%b %Y}", (dd.idxmin(), dd.min() * 100),
            xytext=(12, -4), textcoords="offset points", color=RED, fontsize=9)
for name, s, e in EVENTS:
    for ax in (a1, a2):
        ax.axvspan(pd.Timestamp(s), pd.Timestamp(e), color=GREY, alpha=0.15, lw=0)
    a2.text(pd.Timestamp(s), -3, name, rotation=90, va="top", ha="right", fontsize=8,
            color=GREY)
fig.tight_layout()
fig.savefig(OUT / "fig1_history_drawdown.png")
plt.close(fig)

# ----------------------------- Fig 2: risk profile ---------------------------
fig, ax = plt.subplots(2, 2, figsize=(14, 9.5))
ye = safe_resample_last(px, "year")
ar = ye.pct_change()
ar.iloc[0] = ye.iloc[0] / px.iloc[0] - 1
colors = [GREEN if v >= 0 else RED for v in ar]
ax[0, 0].bar(ar.index.year, ar * 100, color=colors)
ax[0, 0].axhline(0, color="black", lw=0.6)
ax[0, 0].set_title("Calendar-year price return (%) - 2026 is year-to-date", loc="left",
                   fontweight="bold")
ax[0, 0].set_ylabel("%")

rv = ret.rolling(252).std() * np.sqrt(252) * 100
ax[0, 1].plot(rv.index, rv, color=BLUE, lw=1)
ax[0, 1].axhline(vol * 100, color=GREY, ls="--", lw=1)
ax[0, 1].text(rv.index[300], vol * 100 + 1, f"full-sample {vol:.0%}", color=GREY, fontsize=9)
ax[0, 1].set_title("Rolling 1-year volatility (annualised, %)", loc="left", fontweight="bold")

x = ret.values * 100
bins = np.linspace(-12, 12, 97)
ax[1, 0].hist(x, bins=bins, color=BLUE, alpha=0.8, density=True, label="S&P 500 daily")
g_grid = np.linspace(-12, 12, 400)
ax[1, 0].plot(g_grid, np.exp(-0.5 * ((g_grid - x.mean()) / x.std()) ** 2) /
              (x.std() * np.sqrt(2 * np.pi)), color=RED, lw=1.5, label="Normal, same mean/vol")
ax[1, 0].set_yscale("log")
ax[1, 0].set_ylim(1e-5, 2)
ax[1, 0].set_title("Daily return distribution (log density): fat tails", loc="left",
                   fontweight="bold")
ax[1, 0].set_xlabel("Daily return (%)")
ax[1, 0].legend(frameon=False)

hm = mret_all.to_frame("r")
hm["y"], hm["m"] = hm.index.year, hm.index.month
piv = hm.pivot(index="y", columns="m", values="r") * 100
im = ax[1, 1].imshow(piv.values, aspect="auto", cmap="RdYlGn", vmin=-12, vmax=12)
ax[1, 1].set_xticks(range(12))
ax[1, 1].set_xticklabels(list("JFMAMJJASOND"))
ax[1, 1].set_yticks(range(0, len(piv), 4))
ax[1, 1].set_yticklabels(piv.index[::4])
ax[1, 1].grid(False)
ax[1, 1].set_title("Monthly return heatmap (%)", loc="left", fontweight="bold")
fig.colorbar(im, ax=ax[1, 1], shrink=0.8)
fig.tight_layout()
fig.savefig(OUT / "fig2_risk_profile.png")
plt.close(fig)

# ----------------------------- Fig 3: rolling CAGR ---------------------------
fig, a = plt.subplots(figsize=(12, 5))
roll = {}
for y, c in [(10, BLUE), (20, GREEN)]:
    # Exact calendar-year shift via monthly series avoids 252*y trading-day drift
    roll[y] = (monthly_all / monthly_all.shift(12 * y)) ** (1 / y) - 1
    a.plot(roll[y].index, roll[y] * 100, color=c, lw=1.5, label=f"{y}-year rolling CAGR (monthly)")
a.axhline(cagr * 100, color=GREY, ls="--", lw=1)
a.text(px.index[1500], cagr * 100 + 0.4, f"full-sample {cagr:.2%}", color=GREY, fontsize=9)
a.axhline(0, color="black", lw=0.6)
a.set_ylabel("Annualised price return (%)")
a.set_title("Long-run returns are NOT constant: rolling 10- and 20-year price CAGR",
            loc="left", fontweight="bold")
a.legend(frameon=False)
fig.tight_layout()
fig.savefig(OUT / "fig3_rolling_cagr.png")
plt.close(fig)
for y in (10, 20):
    r_ = roll[y].dropna()
    print(f"{y}y rolling CAGR: min {r_.min():.1%} | median {r_.median():.1%} | max {r_.max():.1%}")


# ----------------------------- projection ------------------------------------
def stationary_bootstrap(r, n_paths, n_steps, mean_block, rng):
    """Politis & Romano (1994) stationary bootstrap with circular wrap-around."""
    N = len(r)
    idx = np.empty((n_paths, n_steps), dtype=int)
    idx[:, 0] = rng.integers(0, N, n_paths)
    restart = rng.random((n_paths, n_steps)) < (1.0 / mean_block)
    fresh = rng.integers(0, N, (n_paths, n_steps))
    for t in range(1, n_steps):
        idx[:, t] = np.where(restart[:, t], fresh[:, t], (idx[:, t - 1] + 1) % N)
    return r[idx]


def max_drawdown_paths(paths):
    """Compute maximum drawdown along each simulated path."""
    peaks = np.maximum.accumulate(paths, axis=1)
    dds = paths / peaks - 1.0
    return dds.min(axis=1)


def mean_standard_error(r):
    """Standard error of the average monthly log return: sample std / sqrt(n months)."""
    return float(np.std(r, ddof=1) / np.sqrt(len(r)))


def simulate(log_r, start, g, n_paths, n_steps, rng, exact_median=True, mean_se=0.0):
    """Simulate paths via stationary block bootstrap.
    FIX 2: Uses common random numbers (or passed rng) and optionally recenters
    the cumulative horizon median so negative skewness doesn't bias median CAGR above g.
    mean_se > 0 adds parameter uncertainty: each path gets its own monthly mean offset
    drawn from N(0, mean_se). The bootstrap shocks are drawn first, so they are unchanged.
    """
    r = log_r.values.copy()
    target_monthly_log = np.log1p(g) / 12.0 if g is not None else r.mean()
    r_shifted = r - r.mean() + target_monthly_log
    samp = stationary_bootstrap(r_shifted, n_paths, n_steps, MEAN_BLOCK, rng)
    if mean_se > 0:
        samp = samp + rng.normal(0.0, mean_se, size=(n_paths, 1))

    if exact_median:
        # Skewness of monthly blocks causes median(sum(samp)) > mean(sum(samp)).
        # Adjust per-step drift so the terminal 20y median CAGR equals target g exactly.
        terminal_median_log = np.median(samp.sum(axis=1))
        desired_terminal_log = target_monthly_log * n_steps
        skew_correction = (desired_terminal_log - terminal_median_log) / n_steps
        samp = samp + skew_correction

    paths = start * np.exp(np.cumsum(samp, axis=1))
    return np.hstack([np.full((n_paths, 1), start), paths])


n_steps = HORIZON_YEARS * 12
MEAN_SE_MONTHLY = mean_standard_error(lr.values)
print(f"Average-return uncertainty: monthly SE {MEAN_SE_MONTHLY:.4%} = {MEAN_SE_MONTHLY * 12:.2%} a year "
      f"({'applied' if MEAN_UNCERTAINTY else 'off'})")
start = px.iloc[-1]
dates = pd.date_range(px.index[-1], periods=n_steps + 1, freq=pd.DateOffset(months=1))

# Use Common Random Numbers (same seed per scenario) so scenarios share identical shock sequences
sims = {}
for k, g in SCENARIOS.items():
    rng_scen = np.random.default_rng(SEED)
    sims[k] = simulate(lr, start, g, N_PATHS, n_steps, rng_scen, exact_median=EXACT_MEDIAN_TARGET,
                       mean_se=MEAN_SE_MONTHLY if MEAN_UNCERTAINTY else 0.0)

rows = []
for k, P in sims.items():
    for h in (5, 10, 15, 20):
        lvl = P[:, h * 12]
        cg = (lvl / start) ** (1 / h) - 1
        mdd_h = max_drawdown_paths(P[:, :h * 12 + 1])
        row = {
            "scenario": k,
            "horizon_years": h,
            "end_date": dates[h * 12].date(),
            "prob_below_start": (lvl < start).mean(),
            "mean_level": lvl.mean(),
            "median_max_dd": np.median(mdd_h),
            "p95_worst_dd": np.percentile(mdd_h, 5),
        }
        for q in (5, 25, 50, 75, 95):
            row[f"level_p{q}"] = np.percentile(lvl, q)
        for q in (5, 50, 95):
            row[f"cagr_p{q}"] = np.percentile(cg, q)
        rows.append(row)

table = pd.DataFrame(rows)
table.to_csv(OUT / "projection_percentiles.csv", index=False, float_format="%.4f")
pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 20)
print("\n", table[table.horizon_years.isin([10, 20])][
    ["scenario", "horizon_years", "level_p5", "level_p50", "mean_level", "level_p95",
     "cagr_p5", "cagr_p50", "cagr_p95", "prob_below_start", "median_max_dd"]].round(3).to_string(index=False))

# ---- Future-price CSVs (monthly levels, Nov 2026 -> Nov 2046)
long_frames = []
wide_fut = pd.DataFrame({"date": dates.date, "months_ahead": range(n_steps + 1)})
wide_fut["years_ahead"] = (wide_fut["months_ahead"] / 12).round(4)

for k, P in sims.items():
    slug = SLUG[k]
    q = np.percentile(P, [5, 25, 50, 75, 95], axis=0)
    mean_path = P.mean(axis=0)
    long_frames.append(pd.DataFrame({
        "date": dates.date, "scenario": slug,
        "p5": q[0], "p25": q[1], "p50": q[2], "p75": q[3], "p95": q[4],
        "mean": mean_path}))
    for idx_q, p_val in enumerate([5, 25, 50, 75, 95]):
        wide_fut[f"{slug}_p{p_val}"] = q[idx_q]
    wide_fut[f"{slug}_mean"] = mean_path

    if slug == SAVE_PATHS_FOR:                      # individual paths for CI/PI engine
        paths = pd.DataFrame(P[:N_SAVED_PATHS].T, index=dates.date,
                             columns=[f"path_{i + 1}" for i in range(N_SAVED_PATHS)])
        paths.index.name = "date"
        paths.round(2).to_csv(OUT / f"sp500_future_paths_{slug}.csv")

future = pd.concat(long_frames, ignore_index=True)
num_cols = ["p5", "p25", "p50", "p75", "p95", "mean"]
future[num_cols] = future[num_cols].round(2)
future.to_csv(OUT / "sp500_future_prices.csv", index=False)
wide_fut.to_csv(OUT / "sp500_future_prices_wide.csv", index=False, float_format="%.2f")
(future.pivot(index="date", columns="scenario", values="p50")
       .reindex(columns=list(SLUG.values()))
       .to_csv(OUT / "sp500_future_prices_median_wide.csv"))
print(f"\nFuture-price CSVs written ({len(future):,} rows in long file, {len(wide_fut):,} rows in wide file)")

# ---- Fig 4: fan charts
fig, axes = plt.subplots(1, 3, figsize=(17, 5.8), sharey=True)
hist = px[px.index >= "2000-01-01"]
for a, (k, P) in zip(axes, sims.items()):
    p = {q: np.percentile(P, q, axis=0) for q in (5, 25, 50, 75, 95)}
    mean_p = P.mean(axis=0)
    a.plot(hist.index, hist, color=BLUE, lw=1)
    a.fill_between(dates, p[5], p[95], color=RED, alpha=0.15, lw=0, label="5-95% band")
    a.fill_between(dates, p[25], p[75], color=RED, alpha=0.30, lw=0, label="25-75% band")
    a.plot(dates, p[50], color=RED, lw=2, label="Median (p50)")
    a.plot(dates, mean_p, color=GREY, lw=1.3, ls="--", label="Mean (E[S_t])")
    a.set_yscale("log")
    level_fmt(a)
    a.set_title(k, loc="left", fontweight="bold", fontsize=10)
    a.annotate(f"{p[50][-1]:,.0f}", (dates[-1], p[50][-1]), xytext=(-48, 8),
               textcoords="offset points", color=RED, fontweight="bold")
    a.axvline(px.index[-1], color=GREY, ls=":", lw=1)
axes[0].set_ylabel("Index level (log scale)")
axes[0].legend(frameon=False, loc="upper left", fontsize=8.5)
fig.suptitle("S&P 500 price-index projection to 2046: block-bootstrap fan charts "
             "(not a forecast; price only)", x=0.01, ha="left", fontweight="bold")
fig.tight_layout()
fig.savefig(OUT / "fig4_projection_fan.png")
plt.close(fig)

# ---- Fig 5: terminal distributions
fig, a = plt.subplots(figsize=(11, 5))
for (k, P), c in zip(sims.items(), [GREY, BLUE, RED]):
    a.hist(P[:, -1], bins=np.geomspace(P[:, -1].min(), np.percentile(P[:, -1], 99.5), 80),
           alpha=0.45, color=c, label=f"{k} (median {np.median(P[:, -1]):,.0f})")
a.axvline(start, color="black", ls="--", lw=1)
a.text(start, a.get_ylim()[1] * 0.95, " today", fontsize=9)
a.set_xscale("log")
level_fmt(a, "x")
a.set_xlabel(f"Index level in {dates[-1]:%Y} (log scale)")
a.set_ylabel("Number of simulated paths")
a.set_title("Where could the index be in 2046? Distribution of outcomes", loc="left",
            fontweight="bold")
a.legend(frameon=False)
fig.tight_layout()
fig.savefig(OUT / "fig5_terminal_distribution.png")
plt.close(fig)

# ----------------------------- calibration check + Fig 6 ---------------------
# Walk-forward PIT (Diebold, Gunther, & Tay, 1998): compare unadjusted expanding
# history drift vs Bayes-Stein 50% shrunk drift (Jorion, 1986) toward 5.5% prior.
H = 10
cal = []
rng2 = np.random.default_rng(SEED + 1)
prior_monthly = np.log1p(0.055) / 12.0

for yr in range(1996, 2017):
    origin = pd.Timestamp(f"{yr}-12-31")
    past = lr[lr.index <= origin]
    fut = lr[(lr.index > origin) & (lr.index <= origin + pd.DateOffset(years=H))]
    if len(fut) < H * 12:
        continue
    raw_vals = past.values
    # Bayes-Stein 50% drift shrinkage toward 5.5% structural prior
    shrunk_mean = 0.5 * raw_vals.mean() + 0.5 * prior_monthly
    shrunk_vals = raw_vals - raw_vals.mean() + shrunk_mean

    S_raw = stationary_bootstrap(raw_vals, 2000, H * 12, MEAN_BLOCK, rng2).sum(axis=1)
    S_shrunk = stationary_bootstrap(shrunk_vals, 2000, H * 12, MEAN_BLOCK, rng2).sum(axis=1)
    # Same bootstraps plus a per-path mean offset, using only data available at the origin.
    se_past = mean_standard_error(raw_vals)
    offset = rng2.normal(0.0, se_past * H * 12, size=S_raw.shape)
    S_raw_unc = S_raw + offset
    S_shrunk_unc = S_shrunk + offset
    real = fut.values[:H * 12].sum()
    cal.append({
        "origin": yr,
        "history_months": len(past),
        "realised_10y_logret": real,
        "pit_raw_history": (S_raw < real).mean(),
        "pit_shrunk_5.5pct": (S_shrunk < real).mean(),
        "pit_raw_history_unc": (S_raw_unc < real).mean(),
        "pit_shrunk_5.5pct_unc": (S_shrunk_unc < real).mean(),
    })

cal = pd.DataFrame(cal)
cal.to_csv(OUT / "calibration_check.csv", index=False, float_format="%.4f")
pit_raw = cal["pit_raw_history"]
pit_sh = cal["pit_shrunk_5.5pct"]
pit_raw_u = cal["pit_raw_history_unc"]
pit_sh_u = cal["pit_shrunk_5.5pct_unc"]
print(f"\nWalk-Forward Calibration ({len(cal)} overlapping 10y windows, 1996-2015 origins):")
print(f"  - Raw History Drift   : inside 10-90% band {((pit_raw >= .1) & (pit_raw <= .9)).mean():.0%} (ideal 80%), "
      f"inside 5-95% {((pit_raw >= .05) & (pit_raw <= .95)).mean():.0%} (ideal 90%), mean PIT {pit_raw.mean():.2f}")
print(f"  - Shrunk Drift (5.5%) : inside 10-90% band {((pit_sh >= .1) & (pit_sh <= .9)).mean():.0%} (ideal 80%), "
      f"inside 5-95% {((pit_sh >= .05) & (pit_sh <= .95)).mean():.0%} (ideal 90%), mean PIT {pit_sh.mean():.2f}")
print(f"  - Raw + mean uncertainty    : inside 10-90% band {((pit_raw_u >= .1) & (pit_raw_u <= .9)).mean():.0%} (ideal 80%), "
      f"inside 5-95% {((pit_raw_u >= .05) & (pit_raw_u <= .95)).mean():.0%} (ideal 90%), mean PIT {pit_raw_u.mean():.2f}")
print(f"  - Shrunk + mean uncertainty : inside 10-90% band {((pit_sh_u >= .1) & (pit_sh_u <= .9)).mean():.0%} (ideal 80%), "
      f"inside 5-95% {((pit_sh_u >= .05) & (pit_sh_u <= .95)).mean():.0%} (ideal 90%), mean PIT {pit_sh_u.mean():.2f}")

# Fig 6: Walk-forward PIT calibration diagnostic chart
fig, a = plt.subplots(figsize=(10, 4.5))
a.axhspan(0.05, 0.95, color=GREEN, alpha=0.08, label="90% Coverage Band (5th-95th pct)")
a.axhspan(0.10, 0.90, color=GREEN, alpha=0.15, label="80% Coverage Band (10th-90th pct)")
a.axhline(0.50, color="black", ls="--", lw=0.8, label="Ideal Median (0.50)")
a.plot(cal["origin"], cal["pit_raw_history"], marker="o", color=RED, lw=1.8,
       label=f"Raw Historical Drift (5-95% cov: {((pit_raw >= .05) & (pit_raw <= .95)).mean():.0%})")
a.plot(cal["origin"], cal["pit_shrunk_5.5pct"], marker="s", color=BLUE, lw=1.8, ls="-.",
       label=f"Bayes-Stein Shrunk Drift (5-95% cov: {((pit_sh >= .05) & (pit_sh <= .95)).mean():.0%})")
a.plot(cal["origin"], cal["pit_raw_history_unc"], marker="o", color=RED, lw=1.2, ls=":", alpha=0.7,
       label=f"Raw + mean uncertainty (5-95% cov: {((pit_raw_u >= .05) & (pit_raw_u <= .95)).mean():.0%})")
a.plot(cal["origin"], cal["pit_shrunk_5.5pct_unc"], marker="s", color=BLUE, lw=1.2, ls=":", alpha=0.7,
       label=f"Shrunk + mean uncertainty (5-95% cov: {((pit_sh_u >= .05) & (pit_sh_u <= .95)).mean():.0%})")
a.set_ylim(-0.03, 1.03)
a.set_xlabel("Forecast Origin Year (evaluating subsequent 10-year realized return)")
a.set_ylabel("Realized Return Percentile (PIT)")
a.set_title("Walk-Forward 10-Year Density Calibration (Diebold, Gunther & Tay, 1998 PIT)",
            loc="left", fontweight="bold")
a.legend(frameon=False, loc="lower right", fontsize=8.5)
fig.tight_layout()
fig.savefig(OUT / "fig6_calibration_pit.png")
plt.close(fig)

print("Done. All charts and CSVs written to", OUT)