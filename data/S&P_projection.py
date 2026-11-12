"""
S&P 500: exploratory visuals + 20-year projection (2026 -> 2046).

Input : Investing.com-style daily CSV (Date, Price, Open, High, Low, Vol., Change %)
Output: 5 PNG charts + 5 CSVs:
        sp500_future_prices.csv            monthly projected levels, percentiles per scenario
        sp500_future_prices_median_wide.csv  median level, one column per scenario
        sp500_future_paths_<scenario>.csv  individual simulated paths (for CI/PI engine)
        projection_percentiles.csv         5/10/15/20-year summary table
        calibration_check.csv              walk-forward test of the method

Method for the projection: stationary block bootstrap (Politis & Romano, 1994) of
historical MONTHLY log returns, with the drift optionally shrunk to a forward-looking
assumption. Everything is PRICE-ONLY (the CSV has no dividends).

Run:  python "S&P_projection.py"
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
OUT = Path("outputs")
OUT.mkdir(parents=True, exist_ok=True)
SEED = 7
N_PATHS = 10000
HORIZON_YEARS = 20          # 2026 -> 2046
MEAN_BLOCK = 12             # mean bootstrap block length, in months
# Scenario = target MEDIAN price CAGR. None = resample history with its own drift.
# 3.5% and 5.5% are ILLUSTRATIVE assumptions: replace them with sourced forward-looking
# capital-market assumptions (and subtract/add dividends consistently).
SCENARIOS = {
    "Low drift (3.5% price CAGR)": 0.035,
    "Base drift (5.5% price CAGR)": 0.055,
    "Historical drift (as-is)": None,
}
# Short names used inside the future-price CSVs (keys must match SCENARIOS)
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


# ----------------------------- data -----------------------------------------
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


df = load(CSV)
px = df["Price"]
ret = px.pct_change().dropna()
dd = px / px.cummax() - 1
years = (px.index[-1] - px.index[0]).days / 365.25
cagr = (px.iloc[-1] / px.iloc[0]) ** (1 / years) - 1
vol = ret.std() * np.sqrt(252)

monthly_all = px.resample("ME").last()
mret_all = monthly_all.pct_change()
mret_all.iloc[0] = monthly_all.iloc[0] / px.iloc[0] - 1
# full months only for the bootstrap (drop a partial last month)
monthly = monthly_all.copy()
if px.index[-1] != monthly.index[-1]:
    monthly = monthly.iloc[:-1]
lr = np.log(monthly).diff().dropna()          # monthly log returns

print(f"Rows {len(px):,} | {px.index[0].date()} -> {px.index[-1].date()} | last {px.iloc[-1]:,.2f}")
print(f"Price CAGR {cagr:.2%} | annualised vol {vol:.1%} | max drawdown {dd.min():.1%} "
      f"({dd.idxmin().date()}) | skew {ret.skew():.2f} | excess kurtosis {ret.kurt():.1f}")
print(f"Monthly log returns used for bootstrap: {len(lr)} (to {lr.index[-1].date()})")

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
ye = px.resample("YE").last()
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
g = np.linspace(-12, 12, 400)
ax[1, 0].plot(g, np.exp(-0.5 * ((g - x.mean()) / x.std()) ** 2) /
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
    roll[y] = (px / px.shift(252 * y)) ** (1 / y) - 1       # ~252 trading days/year
    a.plot(roll[y].index, roll[y] * 100, color=c, lw=1.3, label=f"{y}-year rolling CAGR")
a.axhline(cagr * 100, color=GREY, ls="--", lw=1)
a.text(px.index[1500], cagr * 100 + 0.4, f"full-sample {cagr:.1%}", color=GREY, fontsize=9)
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
    N = len(r)
    idx = np.empty((n_paths, n_steps), dtype=int)
    idx[:, 0] = rng.integers(0, N, n_paths)
    restart = rng.random((n_paths, n_steps)) < 1.0 / mean_block
    fresh = rng.integers(0, N, (n_paths, n_steps))
    for t in range(1, n_steps):
        idx[:, t] = np.where(restart[:, t], fresh[:, t], (idx[:, t - 1] + 1) % N)
    return r[idx]


def simulate(log_r, start, g, n_paths, n_steps, rng):
    r = log_r.values.copy()
    if g is not None:                       # shrink the drift, keep the shape (vol, tails)
        r = r - r.mean() + np.log1p(g) / 12
    samp = stationary_bootstrap(r, n_paths, n_steps, MEAN_BLOCK, rng)
    paths = start * np.exp(np.cumsum(samp, axis=1))
    return np.hstack([np.full((n_paths, 1), start), paths])


rng = np.random.default_rng(SEED)
n_steps = HORIZON_YEARS * 12
start = px.iloc[-1]
dates = pd.date_range(px.index[-1], periods=n_steps + 1, freq=pd.DateOffset(months=1))
sims = {k: simulate(lr, start, g, N_PATHS, n_steps, rng) for k, g in SCENARIOS.items()}

rows = []
for k, P in sims.items():
    for h in (5, 10, 15, 20):
        lvl = P[:, h * 12]
        cg = (lvl / start) ** (1 / h) - 1
        row = {"scenario": k, "horizon_years": h, "end_date": dates[h * 12].date(),
               "prob_below_start": (lvl < start).mean()}
        for q in (5, 25, 50, 75, 95):
            row[f"level_p{q}"] = np.percentile(lvl, q)
        for q in (5, 50, 95):
            row[f"cagr_p{q}"] = np.percentile(cg, q)
        rows.append(row)
table = pd.DataFrame(rows)
table.to_csv(OUT / "projection_percentiles.csv", index=False, float_format="%.4f")
pd.set_option("display.width", 200)
print("\n", table[table.horizon_years.isin([10, 20])][
    ["scenario", "horizon_years", "level_p5", "level_p50", "level_p95", "cagr_p5",
     "cagr_p50", "cagr_p95", "prob_below_start"]].round(3).to_string(index=False))

# ---- Future-price CSVs (monthly levels, Nov 2026 -> Nov 2046)
long_frames = []
for k, P in sims.items():
    q = np.percentile(P, [5, 25, 50, 75, 95], axis=0)
    long_frames.append(pd.DataFrame({
        "date": dates.date, "scenario": SLUG[k],
        "p5": q[0], "p25": q[1], "p50": q[2], "p75": q[3], "p95": q[4],
        "mean": P.mean(axis=0)}))
    if SLUG[k] == SAVE_PATHS_FOR:                      # individual paths for CI/PI engine
        paths = pd.DataFrame(P[:N_SAVED_PATHS].T, index=dates.date,
                             columns=[f"path_{i + 1}" for i in range(N_SAVED_PATHS)])
        paths.index.name = "date"
        paths.round(2).to_csv(OUT / f"sp500_future_paths_{SLUG[k]}.csv")
future = pd.concat(long_frames, ignore_index=True)
num_cols = ["p5", "p25", "p50", "p75", "p95", "mean"]
future[num_cols] = future[num_cols].round(2)
future.to_csv(OUT / "sp500_future_prices.csv", index=False)
(future.pivot(index="date", columns="scenario", values="p50")
       .reindex(columns=list(SLUG.values()))
       .to_csv(OUT / "sp500_future_prices_median_wide.csv"))
print(f"\nFuture-price CSVs written ({len(future):,} rows in the long file)")

# ---- Fig 4: fan charts
fig, axes = plt.subplots(1, 3, figsize=(17, 5.8), sharey=True)
hist = px[px.index >= "2000-01-01"]
for a, (k, P) in zip(axes, sims.items()):
    p = {q: np.percentile(P, q, axis=0) for q in (5, 25, 50, 75, 95)}
    a.plot(hist.index, hist, color=BLUE, lw=1)
    a.fill_between(dates, p[5], p[95], color=RED, alpha=0.15, lw=0, label="5-95%")
    a.fill_between(dates, p[25], p[75], color=RED, alpha=0.30, lw=0, label="25-75%")
    a.plot(dates, p[50], color=RED, lw=2, label="Median")
    a.set_yscale("log")
    level_fmt(a)
    a.set_title(k, loc="left", fontweight="bold", fontsize=10)
    a.annotate(f"{p[50][-1]:,.0f}", (dates[-1], p[50][-1]), xytext=(-48, 8),
               textcoords="offset points", color=RED, fontweight="bold")
    a.axvline(px.index[-1], color=GREY, ls=":", lw=1)
axes[0].set_ylabel("Index level (log scale)")
axes[0].legend(frameon=False, loc="upper left")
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

# ----------------------------- calibration check -----------------------------
# Walk-forward: at each year-end origin, use only data up to then, simulate 10 years,
# and see where the REALISED 10-year return falls in the simulated distribution.
H = 10
cal = []
rng2 = np.random.default_rng(SEED + 1)
for yr in range(1996, 2017):
    origin = pd.Timestamp(f"{yr}-12-31")
    past = lr[lr.index <= origin]
    fut = lr[(lr.index > origin) & (lr.index <= origin + pd.DateOffset(years=H))]
    if len(fut) < H * 12:
        continue
    S = stationary_bootstrap(past.values, 2000, H * 12, MEAN_BLOCK, rng2).sum(axis=1)
    real = fut.values[:H * 12].sum()
    cal.append({"origin": yr, "history_months": len(past),
                "realised_10y_logret": real, "percentile_in_forecast": (S < real).mean()})
cal = pd.DataFrame(cal)
cal.to_csv(OUT / "calibration_check.csv", index=False, float_format="%.4f")
pit = cal["percentile_in_forecast"]
print(f"\nCalibration (history-drift bootstrap, {len(cal)} overlapping 10y windows): "
      f"inside 10-90% band {((pit >= .1) & (pit <= .9)).mean():.0%} (ideal 80%), "
      f"inside 5-95% {((pit >= .05) & (pit <= .95)).mean():.0%} (ideal 90%), "
      f"mean percentile {pit.mean():.2f} (ideal 0.50)")
# ----------------------------- export: future prices -------------------------
SLUG = {"Low drift (3.5% price CAGR)": "low",
        "Base drift (5.5% price CAGR)": "base",
        "Historical drift (as-is)": "hist"}
fut = pd.DataFrame({"date": dates.date, "months_ahead": range(n_steps + 1)})
fut["years_ahead"] = (fut["months_ahead"] / 12).round(4)
for k, P in sims.items():
    for q in (5, 25, 50, 75, 95):
        fut[f"{SLUG[k]}_p{q}"] = np.percentile(P, q, axis=0)
fut.to_csv(OUT / "sp500_projection_2026_2046.csv", index=False, float_format="%.2f")
print(f"Projection file: {len(fut)} rows, {fut['date'].iloc[0]} -> {fut['date'].iloc[-1]}")
print("Done. Files written to", OUT)