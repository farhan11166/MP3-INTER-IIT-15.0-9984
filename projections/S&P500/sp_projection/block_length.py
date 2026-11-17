"""Task 2: block length from arch, a cross-check against arch's StationaryBootstrap, and a
multi-seed comparison of projection results across mean block lengths."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .simulation import max_drawdown_paths, stationary_bootstrap_indices

PCTS = (5, 25, 50, 75, 95)


def arch_block_lengths(r: np.ndarray) -> pd.DataFrame:
    """arch.bootstrap.optimal_block_length (Politis & White 2004, corrected by Patton, Politis &
    White 2009) for the returns, squared demeaned returns and absolute demeaned returns.

    arch returns a DataFrame with columns ``stationary`` and ``circular``; one row per series.
    """
    import arch
    from arch.bootstrap import optimal_block_length

    r = np.asarray(r, dtype=float)
    d = r - r.mean()
    series = {"returns": r, "squared_demeaned": d ** 2, "absolute_demeaned": np.abs(d)}
    rows = []
    for name, x in series.items():
        res = optimal_block_length(x)
        if not isinstance(res, pd.DataFrame) or "stationary" not in res.columns:
            raise TypeError(f"unexpected optimal_block_length return: {type(res)}")
        rows.append({"series": name, "stationary": float(res["stationary"].iloc[0]),
                     "circular": float(res["circular"].iloc[0])})
    out = pd.DataFrame(rows).set_index("series")
    out.attrs["arch_version"] = arch.__version__
    return out


def recommended_block(r: np.ndarray, series: str = "squared_demeaned") -> float:
    """Stationary-bootstrap block length from arch for the chosen series, floored at 1 month."""
    return max(1.0, float(arch_block_lengths(r).loc[series, "stationary"]))


def realised_mean_block(idx: np.ndarray, n_obs: int) -> float:
    """Mean block length implied by an index array: 1 / (share of steps that start a new block).
    A step continues a block when it is the next observation (circularly)."""
    cont = idx[:, 1:] == (idx[:, :-1] + 1) % n_obs
    return float(1.0 / (1.0 - cont.mean()))


def crosscheck_with_arch(r: np.ndarray, mean_block: float, n_steps: int, n_reps: int,
                         seed: int) -> pd.DataFrame:
    """Compare this package's stationary bootstrap with arch.bootstrap.StationaryBootstrap on the
    realised mean block length and the distribution of n_steps-month summed returns."""
    from arch.bootstrap import StationaryBootstrap
    from scipy.stats import ks_2samp

    r = np.asarray(r, dtype=float)
    n = len(r)
    own = stationary_bootstrap_indices(n, n_reps, n_steps, mean_block, np.random.default_rng(seed))
    bs = StationaryBootstrap(mean_block, r, seed=seed)
    # arch draws index arrays as long as the data; a stationary bootstrap is stationary, so the
    # first n_steps entries of each draw have the same distribution as an n_steps-long path.
    reps = max(1, int(np.ceil(n_steps / n)))
    arch_idx = np.empty((n_reps, n_steps), dtype=int)
    for i in range(n_reps):
        arch_idx[i] = np.concatenate([np.asarray(bs.update_indices()).ravel()
                                      for _ in range(reps)])[:n_steps]
    # concatenating arch draws inserts a forced restart every n steps; measure only within draws
    win = min(n, n_steps)
    s_own, s_arch = r[own].sum(axis=1), r[arch_idx].sum(axis=1)
    ks = ks_2samp(s_own, s_arch)
    rows = [{"statistic": "mean_block_target", "own": mean_block, "arch": mean_block},
            {"statistic": "mean_block_realised", "own": realised_mean_block(own[:, :win], n),
             "arch": realised_mean_block(arch_idx[:, :win], n)}]
    for q in PCTS:
        rows.append({"statistic": f"sum_{n_steps}m_p{q}", "own": np.percentile(s_own, q),
                     "arch": np.percentile(s_arch, q)})
    rows += [{"statistic": f"sum_{n_steps}m_mean", "own": s_own.mean(), "arch": s_arch.mean()},
             {"statistic": f"sum_{n_steps}m_sd", "own": s_own.std(ddof=1), "arch": s_arch.std(ddof=1)},
             {"statistic": "ks_statistic", "own": ks.statistic, "arch": np.nan},
             {"statistic": "ks_pvalue", "own": ks.pvalue, "arch": np.nan}]
    return pd.DataFrame(rows)


def path_metrics(P: np.ndarray, start: float, horizons: list[int]) -> list[dict]:
    rows = []
    for h in horizons:
        lvl = P[:, h * 12]
        mdd = max_drawdown_paths(P[:, :h * 12 + 1])
        q = np.percentile(lvl, PCTS)
        row = {"horizon_years": h, **{f"level_p{p}": v for p, v in zip(PCTS, q)},
               "p95_p5_ratio": q[-1] / q[0],
               "cagr_p50": (q[2] / start) ** (1 / h) - 1,
               "prob_below_start": float((lvl < start).mean()),
               "median_max_dd": float(np.median(mdd)),
               "p95_worst_dd": float(np.percentile(mdd, 5))}
        rows.append(row)
    return rows


def compare_block_lengths(simulate_fn, scenarios, blocks: dict[str, float], seeds: list[int],
                          start: float, horizons: list[int]) -> pd.DataFrame:
    """Run every scenario for every block length and seed. ``simulate_fn(scenario, mean_block, rng)``
    returns paths (n_paths, n_steps + 1). The same seed gives the same uniforms for every block length (common random
    numbers), so block-length differences are paired comparisons."""
    rows = []
    for s in scenarios:
        for label, b in blocks.items():
            for seed in seeds:
                P = simulate_fn(s, b, np.random.default_rng(seed))
                for m in path_metrics(P, start, horizons):
                    rows.append({"scenario": s.key, "block_label": label, "mean_block": b,
                                 "seed": seed, **m})
    return pd.DataFrame(rows)


METRICS = ["level_p5", "level_p25", "level_p50", "level_p75", "level_p95", "p95_p5_ratio",
           "prob_below_start", "median_max_dd", "p95_worst_dd"]


def summarise(df: pd.DataFrame, reference_label: str) -> pd.DataFrame:
    """Mean and seed-to-seed SD per block length, plus the paired difference vs the reference
    block (same seed) with its standard error and t-statistic."""
    keys = ["scenario", "horizon_years"]
    ref = df[df.block_label == reference_label].set_index(keys + ["seed"])[METRICS]
    out = []
    for (scen, h, label), g in df.groupby(keys + ["block_label"], sort=False):
        b = g.mean_block.iloc[0]
        cur = g.set_index(keys + ["seed"])[METRICS]
        diff = cur - ref.loc[cur.index]
        n = len(g)
        for m in METRICS:
            d = diff[m]
            se = d.std(ddof=1) / np.sqrt(n) if n > 1 else np.nan
            out.append({"scenario": scen, "horizon_years": h, "block_label": label, "mean_block": b,
                        "metric": m, "mean": g[m].mean(), "seed_sd": g[m].std(ddof=1),
                        "seed_min": g[m].min(), "seed_max": g[m].max(), "n_seeds": n,
                        f"diff_vs_{reference_label}": d.mean(), "diff_se": se,
                        "diff_t": d.mean() / se if se and se > 0 else np.nan})
    return pd.DataFrame(out)


def plot_comparison(summary: pd.DataFrame, horizon: int, names: dict[str, str], out: Path,
                    fname: str) -> None:
    import matplotlib.pyplot as plt

    colors = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]  # categorical slots 1-4, fixed order
    panels = [("level_p5", "5th percentile level"), ("level_p95", "95th percentile level"),
              ("p95_p5_ratio", "p95 / p5 ratio"), ("prob_below_start", "P(below start)"),
              ("median_max_dd", "Median max drawdown"), ("p95_worst_dd", "95th-pct worst drawdown")]
    s = summary[summary.horizon_years == horizon]
    fig, axes = plt.subplots(2, 3, figsize=(14, 7.5))
    for ax, (m, title) in zip(axes.ravel(), panels):
        groups = list(s[s.metric == m].groupby("scenario", sort=False))
        if m == "p95_p5_ratio":  # scenarios differ only by a constant drift -> identical ratio
            groups = [("all scenarios (identical: shared shocks)", groups[0][1])]
            colors_m = ["#52514e"]
        else:
            colors_m = colors
        for (scen, g), c in zip(groups, colors_m):
            g = g.sort_values("mean_block")
            ax.errorbar(g.mean_block, g["mean"], yerr=[g["mean"] - g.seed_min, g.seed_max - g["mean"]],
                        color=c, lw=2, marker="o", ms=6, capsize=3, label=names.get(scen, scen))
        ax.set_title(title, loc="left", fontweight="bold", fontsize=10)
        ax.set_xlabel("Mean block length (months)")
        ax.set_xticks([b for b in sorted(s.mean_block.unique()) if float(b).is_integer()])
        if m == "p95_p5_ratio":
            ax.legend(frameon=False, fontsize=8)
        if m.startswith(("prob", "median_max", "p95_worst")):
            ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0%}"))
        elif m.startswith("level"):
            ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    axes[0, 0].legend(frameon=False, fontsize=8)
    n = int(s.n_seeds.iloc[0])
    extra = [b for b in sorted(s.mean_block.unique()) if not float(b).is_integer()]
    note = f"; extra point at {extra[0]:.1f} = arch recommendation" if extra else ""
    fig.suptitle(f"Effect of mean block length at the {horizon}-year horizon\n"
                 f"(points = mean over {n} seeds; bars = min-max across seeds{note})",
                 x=0.01, ha="left", fontweight="bold")
    fig.tight_layout()
    fig.savefig(out / fname)
    plt.close(fig)


def shuffled_control(r: np.ndarray, blocks: dict[str, float], n_paths: int, n_steps: int,
                     seed: int, n_perms: int = 50) -> pd.DataFrame:
    """Null distribution: the same bootstrap on ``n_perms`` random permutations of the demeaned
    history (all time dependence removed), versus the real ordering.

    Reports, per block length, the real value, the mean and SD across permutations and a z-score.
    The permutation mean is what the block length does with no dependence at all (any change is a
    finite-sample effect of a short circular sample). The permutation SD shows how much the
    result depends on the particular history: it grows with the block length because the sample
    holds fewer independent blocks. The z-score says whether the real ordering is unusual.
    Metrics are driftless (demeaned returns), so drawdowns are larger than in the scenarios.
    """
    x0 = np.asarray(r, dtype=float) - np.mean(r)
    n = len(x0)

    def metrics(x, rng):
        out = {}
        for label, b in blocks.items():
            s = np.cumsum(x[stationary_bootstrap_indices(n, n_paths, n_steps, b, rng(label))], axis=1)
            P = np.exp(np.hstack([np.zeros((n_paths, 1)), s]))
            out[label] = (float(s[:, -1].std(ddof=1)), float(np.median(max_drawdown_paths(P))))
        return out

    real = metrics(x0, lambda _: np.random.default_rng(seed))
    perms = [metrics(np.random.default_rng([seed, k]).permutation(x0),
                     lambda _, k=k: np.random.default_rng([seed, k, 1])) for k in range(n_perms)]
    rows = []
    for label, b in blocks.items():
        for j, metric in enumerate(["sum_sd", "median_max_dd"]):
            null = np.array([p[label][j] for p in perms])
            rows.append({"block_label": label, "mean_block": b, "metric": metric,
                         "real": real[label][j], "perm_mean": null.mean(), "perm_sd": null.std(ddof=1),
                         "z_real_vs_perm": (real[label][j] - null.mean()) / null.std(ddof=1),
                         "n_perms": n_perms, "n_steps": n_steps})
    return pd.DataFrame(rows)
