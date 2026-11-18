"""Charts. Every title and label is derived from the data and the config."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

BLUE, RED, GREY, GREEN = "#1f4e79", "#c0392b", "#7f8c8d", "#2e8b57"
plt.rcParams.update({"figure.dpi": 130, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True,
                     "grid.alpha": 0.25, "font.size": 10})


def level_fmt(ax, axis="y"):
    f = mt.FuncFormatter(lambda v, _: f"{v:,.0f}")
    target = ax.yaxis if axis == "y" else ax.xaxis
    target.set_major_formatter(f)
    target.set_minor_formatter(mt.NullFormatter())


def nice_log_ticks(lo: float, hi: float) -> list[float]:
    """1-2-3-5 style ticks spanning [lo, hi] for a log axis."""
    ticks = []
    for e in range(int(np.floor(np.log10(lo))), int(np.ceil(np.log10(hi))) + 1):
        for m in (1, 2, 3, 5):
            v = m * 10.0 ** e
            if lo <= v <= hi:
                ticks.append(v)
    return ticks


def fig_history(px: pd.Series, dd: pd.Series, events, asset: str, out: Path) -> None:
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(12, 7.5), sharex=True,
                                 gridspec_kw={"height_ratios": [3, 1.4]})
    a1.plot(px.index, px, color=BLUE, lw=1.1)
    a1.set_yscale("log")
    level_fmt(a1)
    a1.set_yticks(nice_log_ticks(px.min(), px.max()))
    a1.set_ylabel("Index level (log scale)")
    a1.set_title(f"{asset} price index, {px.index[0]:%Y} to {px.index[-1]:%b %Y} "
                 "(price only, no dividends)", loc="left", fontweight="bold")
    a1.annotate(f"{px.iloc[-1]:,.0f}", (px.index[-1], px.iloc[-1]), xytext=(-40, 8),
                textcoords="offset points", color=BLUE, fontweight="bold")
    a2.fill_between(dd.index, dd * 100, 0, color=RED, alpha=0.55, lw=0)
    a2.set_ylabel("Drawdown from peak (%)")
    a2.annotate(f"Max {dd.min():.0%}\n{dd.idxmin():%b %Y}", (dd.idxmin(), dd.min() * 100),
                xytext=(12, -4), textcoords="offset points", color=RED, fontsize=9)
    for name, s, e in events:
        if pd.Timestamp(e) < px.index[0] or pd.Timestamp(s) > px.index[-1]:
            continue
        for ax in (a1, a2):
            ax.axvspan(pd.Timestamp(s), pd.Timestamp(e), color=GREY, alpha=0.15, lw=0)
        a2.text(pd.Timestamp(s), -3, name, rotation=90, va="top", ha="right", fontsize=8, color=GREY)
    fig.tight_layout()
    fig.savefig(out / "fig1_history_drawdown.png")
    plt.close(fig)


def fig_risk_profile(px: pd.Series, ret: pd.Series, vol: float, annual: pd.Series,
                     mret_all: pd.Series, out: Path) -> None:
    fig, ax = plt.subplots(2, 2, figsize=(14, 9.5))
    colors = [GREEN if v >= 0 else RED for v in annual]
    ax[0, 0].bar(annual.index.year, annual * 100, color=colors)
    ax[0, 0].axhline(0, color="black", lw=0.6)
    ytd = "" if px.index[-1].is_year_end else f" - {px.index[-1].year} is year-to-date"
    ax[0, 0].set_title(f"Calendar-year price return (%){ytd}", loc="left", fontweight="bold")
    ax[0, 0].set_ylabel("%")

    rv = ret.rolling(252).std() * np.sqrt(252) * 100
    ax[0, 1].plot(rv.index, rv, color=BLUE, lw=1)
    ax[0, 1].axhline(vol * 100, color=GREY, ls="--", lw=1)
    ax[0, 1].text(rv.index[min(300, len(rv) - 1)], vol * 100 + 1, f"full-sample {vol:.0%}",
                  color=GREY, fontsize=9)
    ax[0, 1].set_title("Rolling 1-year volatility (annualised, %)", loc="left", fontweight="bold")

    x = ret.values * 100
    bins = np.linspace(-12, 12, 97)
    ax[1, 0].hist(x, bins=bins, color=BLUE, alpha=0.8, density=True, label="Daily returns")
    g = np.linspace(-12, 12, 400)
    ax[1, 0].plot(g, np.exp(-0.5 * ((g - x.mean()) / x.std()) ** 2) / (x.std() * np.sqrt(2 * np.pi)),
                  color=RED, lw=1.5, label="Normal, same mean/vol")
    ax[1, 0].set_yscale("log")
    ax[1, 0].set_ylim(1e-5, 2)
    ax[1, 0].set_title("Daily return distribution (log density): fat tails", loc="left",
                       fontweight="bold")
    ax[1, 0].set_xlabel("Daily return (%)")
    ax[1, 0].legend(frameon=False)

    hm = mret_all.to_frame("r")
    hm["y"], hm["m"] = hm.index.year, hm.index.month
    piv = hm.pivot(index="y", columns="m", values="r").reindex(columns=range(1, 13)) * 100
    im = ax[1, 1].imshow(piv.values, aspect="auto", cmap="RdYlGn", vmin=-12, vmax=12)
    ax[1, 1].set_xticks(range(12))
    ax[1, 1].set_xticklabels(list("JFMAMJJASOND"))
    ax[1, 1].set_yticks(range(0, len(piv), 4))
    ax[1, 1].set_yticklabels(piv.index[::4])
    ax[1, 1].grid(False)
    ax[1, 1].set_title("Monthly return heatmap (%)", loc="left", fontweight="bold")
    fig.colorbar(im, ax=ax[1, 1], shrink=0.8)
    fig.tight_layout()
    fig.savefig(out / "fig2_risk_profile.png")
    plt.close(fig)


def fig_rolling_cagr(roll: dict[int, pd.Series], cagr: float, px: pd.Series, out: Path,
                     ylabel: str = "Annualised price return (%)",
                     fname: str = "fig3_rolling_cagr.png") -> None:
    fig, a = plt.subplots(figsize=(12, 5))
    for (y, s), c in zip(roll.items(), [BLUE, GREEN, RED, GREY]):
        a.plot(s.index, s * 100, color=c, lw=1.5, label=f"{y}-year rolling CAGR (monthly)")
    a.axhline(cagr * 100, color=GREY, ls="--", lw=1)
    a.text(px.index[min(1500, len(px) - 1)], cagr * 100 + 0.4, f"full-sample {cagr:.2%}",
           color=GREY, fontsize=9)
    a.axhline(0, color="black", lw=0.6)
    a.set_ylabel(ylabel)
    yrs = " and ".join(f"{y}" for y in roll)
    a.set_title(f"Long-run returns are NOT constant: rolling {yrs}-year CAGR", loc="left",
                fontweight="bold")
    a.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(out / fname)
    plt.close(fig)


def fig_fan(sims: dict[str, np.ndarray], names: dict[str, str], dates: pd.DatetimeIndex,
            hist: pd.Series, asset: str, basis_note: str, out: Path,
            fname: str = "fig4_projection_fan.png") -> None:
    n = len(sims)
    fig, axes = plt.subplots(1, n, figsize=(5.7 * n, 5.8), sharey=True, squeeze=False)
    axes = axes[0]
    for a, (k, P) in zip(axes, sims.items()):
        p = {q: np.percentile(P, q, axis=0) for q in (5, 25, 50, 75, 95)}
        a.plot(hist.index, hist, color=BLUE, lw=1)
        a.fill_between(dates, p[5], p[95], color=RED, alpha=0.15, lw=0, label="5-95% band")
        a.fill_between(dates, p[25], p[75], color=RED, alpha=0.30, lw=0, label="25-75% band")
        a.plot(dates, p[50], color=RED, lw=2, label="Median (p50)")
        a.plot(dates, P.mean(axis=0), color=GREY, lw=1.3, ls="--", label="Mean (E[S_t])")
        a.set_yscale("log")
        level_fmt(a)
        a.set_title(names[k], loc="left", fontweight="bold", fontsize=10)
        a.annotate(f"{p[50][-1]:,.0f}", (dates[-1], p[50][-1]), xytext=(-48, 8),
                   textcoords="offset points", color=RED, fontweight="bold")
        a.axvline(dates[0], color=GREY, ls=":", lw=1)
    axes[0].set_ylabel("Index level (log scale)")
    axes[0].legend(frameon=False, loc="upper left", fontsize=8.5)
    fig.suptitle(f"{asset} projection to {dates[-1]:%b %Y}: block-bootstrap fan charts "
                 f"(not a forecast; {basis_note})", x=0.01, ha="left", fontweight="bold")
    fig.tight_layout()
    fig.savefig(out / fname)
    plt.close(fig)


def fig_terminal(sims: dict[str, np.ndarray], names: dict[str, str], start: float,
                 dates: pd.DatetimeIndex, out: Path, fname: str = "fig5_terminal_distribution.png"):
    fig, a = plt.subplots(figsize=(11, 5))
    for (k, P), c in zip(sims.items(), [GREY, BLUE, RED, GREEN] * 4):
        a.hist(P[:, -1], bins=np.geomspace(P[:, -1].min(), np.percentile(P[:, -1], 99.5), 80),
               alpha=0.45, color=c, label=f"{names[k]} (median {np.median(P[:, -1]):,.0f})")
    a.axvline(start, color="black", ls="--", lw=1)
    a.text(start, a.get_ylim()[1] * 0.95, " today", fontsize=9)
    a.set_xscale("log")
    level_fmt(a, "x")
    a.set_xlabel(f"Index level in {dates[-1]:%b %Y} (log scale)")
    a.set_ylabel("Number of simulated paths")
    a.set_title(f"Where could the index be in {dates[-1]:%b %Y}? Distribution of outcomes",
                loc="left", fontweight="bold")
    a.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(out / fname)
    plt.close(fig)


def fig_calibration(cal: pd.DataFrame, cols: dict[str, str], cov, horizon: int, out: Path) -> None:
    fig, a = plt.subplots(figsize=(10, 4.5))
    a.axhspan(0.05, 0.95, color=GREEN, alpha=0.08, label="90% Coverage Band (5th-95th pct)")
    a.axhspan(0.10, 0.90, color=GREEN, alpha=0.15, label="80% Coverage Band (10th-90th pct)")
    a.axhline(0.50, color="black", ls="--", lw=0.8, label="Ideal Median (0.50)")
    styles = {"raw": dict(marker="o", color=RED, lw=1.8),
              "shrunk": dict(marker="s", color=BLUE, lw=1.8, ls="-."),
              "raw_unc": dict(marker="o", color=RED, lw=1.2, ls=":", alpha=0.7),
              "shrunk_unc": dict(marker="s", color=BLUE, lw=1.2, ls=":", alpha=0.7)}
    for k, (label, col) in cols.items():
        a.plot(cal["origin"], cal[col], label=f"{label} (5-95% cov: {cov(cal[col], .05, .95):.0%})",
               **styles[k])
    a.set_ylim(-0.03, 1.03)
    a.set_xlabel(f"Forecast Origin Year (evaluating subsequent {horizon}-year realized return)")
    a.set_ylabel("Realized Return Percentile (PIT)")
    a.set_title(f"Walk-Forward {horizon}-Year Density Calibration (Diebold, Gunther & Tay, 1998 PIT)",
                loc="left", fontweight="bold")
    a.legend(frameon=False, loc="lower right", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(out / "fig6_calibration_pit.png")
    plt.close(fig)
