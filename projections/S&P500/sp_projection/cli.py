"""Command-line entry point: ``python -m sp_projection --csv <daily prices.csv> [options]``.

Several assets: put them in the ``assets`` list of a --config JSON file (the S&P 500 first).
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from . import plots
from .block_length import (arch_block_lengths, compare_block_lengths, crosscheck_with_arch,
                           plot_comparison, shuffled_control, summarise)
from .calibration import coverage, walk_forward_pit
from .config import load_config, scenarios
from .history_stats import rolling_cagr_distribution
from .marketdata import month_end_last, year_end_last
from .multiasset import (NO_DIVIDENDS, REBALANCE, correlation_check, load_asset,  # noqa: F401
                         load_market, portfolio_paths, scenario_targets)
from .reporting import (PCTS, future_dates, percentile_table, reporting_horizons, retirement_outcome,
                        stamp, write_future_prices)
from .simulation import max_drawdown_paths, mean_standard_error, simulate_assets


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", help="JSON file merged over the defaults in config.py")
    p.add_argument("--csv", help="daily price CSV of the first asset (S&P 500)")
    p.add_argument("--tr-csv", help="daily total-return index CSV of the first asset (optional)")
    p.add_argument("--dividend-source", help="where the total-return CSV came from (free text)")
    p.add_argument("--dividend-accessed", help="date the total-return data was obtained")
    p.add_argument("--target-basis", choices=["price", "total"],
                   help="scenario targets are price or total-return CAGRs")
    p.add_argument("--out-dir", help="output folder (default: projections/S&P500/outputs)")
    p.add_argument("--seed", type=int)
    p.add_argument("--n-paths", type=int)
    p.add_argument("--horizon-years", type=int)
    p.add_argument("--mean-block", help="mean bootstrap block length in months, or 'auto' (arch)")
    p.add_argument("--block-comparison", action="store_true",
                   help="also run the block-length comparison (Task 2)")
    p.add_argument("--calendar-backend", choices=["auto", "exchange_calendars",
                                                  "pandas_market_calendars", "fallback"])
    p.add_argument("--no-plots", action="store_true", help="skip the PNG charts")
    p.add_argument("--no-calibration", action="store_true", help="skip the walk-forward PIT check")
    return p.parse_args(argv)


def run(cfg: dict, make_plots: bool = True, calibrate: bool = True, verbose: bool = True,
        block_comparison: bool = False) -> dict:
    say = print if verbose else (lambda *a, **k: None)
    assets = cfg["assets"]
    missing = [a["key"] for a in assets if not a.get("csv")]
    if missing:
        raise SystemExit(f"No input CSV for {missing}: pass --csv <path> (first asset) or set "
                         "\"csv\" for every asset in the --config file.")
    basis = cfg["target_basis"]
    no_tr = [a["key"] for a in assets if not a.get("tr_csv")]
    if basis == "total" and no_tr:
        raise SystemExit(f"target_basis 'total' needs a total-return CSV for every asset; missing: {no_tr}")
    out = (Path(cfg["out_dir"]) if cfg.get("out_dir")
           else Path(__file__).resolve().parents[1] / "outputs")
    out.mkdir(parents=True, exist_ok=True)
    scen = scenarios(cfg)
    names = {s.key: s.name(basis) for s in scen}
    slugs = {s.key: s.slug for s in scen}

    mkt = load_market(assets, cfg["calendar_backend"])
    keys, k0 = mkt.keys, mkt.keys[0]
    n_assets = len(keys)
    targets = {s["key"]: scenario_targets(s, keys) for s in cfg["scenarios"]}
    px = mkt.px[k0]
    lr = mkt.price_lr[k0]
    div = mkt.div_lr[k0] if mkt.div_lr is not None and mkt.has_div[k0] else None
    month_info = mkt.month_info[k0]
    dsrc = "; ".join(f"{k}: {mkt.dividend_source[k]}" for k in keys) if n_assets > 1 \
        else mkt.dividend_source[k0]
    meta = {"target_basis": basis, "dividend_source": dsrc}

    # ---- first-asset history diagnostics
    monthly_all = month_end_last(px)
    ret = px.pct_change().dropna()
    dd = px / px.cummax() - 1
    years = (px.index[-1] - px.index[0]).days / 365.25
    cagr = (px.iloc[-1] / px.iloc[0]) ** (1 / years) - 1
    vol = ret.std() * np.sqrt(252)
    mret_all = monthly_all.pct_change()
    mret_all.iloc[0] = monthly_all.iloc[0] / px.iloc[0] - 1
    say(f"Rows {len(px):,} | {px.index[0].date()} -> {px.index[-1].date()} | last {px.iloc[-1]:,.2f}")
    say(f"Daily Price CAGR {cagr:.2%} | Full-Month Sample CAGR {np.expm1(lr.mean() * 12):.2%} | "
        f"Annualised Vol {vol:.1%} | Max DD {dd.min():.1%} ({dd.idxmin().date()})")
    say(f"Daily Skew {ret.skew():.2f} | Daily Excess Kurtosis {ret.kurt():.1f} | "
        f"Monthly Log-Ret Skew {lr.skew():.2f}")
    say(f"Last data date {month_info['last_date']}: month "
        f"{'complete, kept' if month_info['last_month_complete'] else 'incomplete, dropped'} "
        f"(calendar: {month_info['calendar']})")
    say(f"Monthly log returns used for bootstrap: {len(lr)} ({lr.index[0].date()} to {lr.index[-1].date()})")
    if n_assets > 1:
        sm = mkt.sample
        say(f"Assets: {', '.join(keys)}. Common sample {sm['common_start']} to {sm['common_end']} "
            f"({sm['n_months']} months); own starts "
            + ", ".join(f"{k} {v}" for k, v in sm["own_start"].items())
            + f"; truncated by {', '.join(sm['truncated_by'])}")
        stamp(pd.DataFrame({"asset": keys, "name": [mkt.names[k] for k in keys],
                            "own_first_month": [sm["own_start"][k] for k in keys],
                            "own_months": [sm["own_months"][k] for k in keys],
                            "last_daily_date": [mkt.px[k].index[-1].date() for k in keys],
                            "common_start": sm["common_start"], "common_end": sm["common_end"],
                            "common_months": sm["n_months"],
                            "dividend_source": [mkt.dividend_source[k] for k in keys]}),
              target_basis=basis).to_csv(out / "sample_info.csv", index=False)
    say(f"Targets are {basis.upper()} CAGRs. Dividends: {dsrc}")
    if div is not None:
        say(f"Dividend return ({k0}): mean {np.expm1(12 * div.mean()):.2%} a year over "
            f"{lr.index[0].date()} to {lr.index[-1].date()} ({len(div)} months; "
            f"{(div < 0).sum()} negative months)")
    if mkt.div_lr is not None:
        frames = [pd.DataFrame({"month": mkt.price_lr.index.date, "asset": k,
                                "price_logret": mkt.price_lr[k].values,
                                "dividend_logret": mkt.div_lr[k].values,
                                "total_logret": (mkt.price_lr[k] + mkt.div_lr[k]).values})
                  for k in keys if mkt.has_div[k]]
        stamp(pd.concat(frames, ignore_index=True), **meta).to_csv(
            out / "dividend_history.csv", index=False, float_format="%.6f")

    arch_bl = arch_block_lengths(lr.values)
    stamp(arch_bl.reset_index(), return_basis="price", asset=k0).to_csv(
        out / "block_length_arch.csv", index=False, float_format="%.4f")
    say(f"arch {arch_bl.attrs['arch_version']} optimal_block_length (stationary, months): "
        + ", ".join(f"{k} {v:.2f}" for k, v in arch_bl["stationary"].items()))
    arch_block = max(1.0, float(arch_bl.loc[cfg["block_length_series"], "stationary"]))
    mean_block = arch_block if cfg["mean_block"] == "auto" else float(cfg["mean_block"])
    say(f"Mean block length used: {mean_block:.4g} months"
        + (f" (arch, {cfg['block_length_series']})" if cfg["mean_block"] == "auto" else ""))

    roll = {y: (monthly_all / monthly_all.shift(12 * y)) ** (1 / y) - 1 for y in cfg["rolling_cagr_years"]}
    for y, r_ in roll.items():
        r_ = r_.dropna()
        if len(r_):
            say(f"{y}y rolling CAGR: min {r_.min():.1%} | median {r_.median():.1%} | max {r_.max():.1%}")
    hist_tabs = [rolling_cagr_distribution(lr, cfg["rolling_cagr_years"], "price")]
    if div is not None:
        hist_tabs.append(rolling_cagr_distribution(lr + div, cfg["rolling_cagr_years"], "total"))
    hist_tab = stamp(pd.concat(hist_tabs, ignore_index=True), asset=k0, **meta)
    hist_tab.to_csv(out / "historical_cagr_distribution.csv", index=False, float_format="%.4f")
    if make_plots:
        plots.fig_history(px, dd, cfg["events"], mkt.names[k0], out)
        annual = year_end_last(px).pct_change()
        annual.iloc[0] = year_end_last(px).iloc[0] / px.iloc[0] - 1
        plots.fig_risk_profile(px, ret, vol, annual, mret_all, out)
        plots.fig_rolling_cagr(roll, cagr, px, out)

    # ---- projection: all assets jointly, one month index
    horizon = int(cfg["horizon_years"])
    n_steps = horizon * 12
    mean_se = mean_standard_error(mkt.price_lr.values)
    mean_corr = np.corrcoef(mkt.price_lr.values, rowvar=False) if n_assets > 1 else None
    say(f"Average-return uncertainty: monthly SE {mean_se[0]:.4%} = {mean_se[0] * 12:.2%} a year "
        f"({'applied' if cfg['mean_uncertainty'] else 'off'})")
    start = mkt.start_levels
    dates = future_dates(mkt.last_date, n_steps)
    d_all = None if mkt.div_lr is None else mkt.div_lr.values

    def sim_all(tgts, b, rng):
        return simulate_assets(mkt.price_lr.values, start, tgts, cfg["n_paths"], n_steps, b, rng,
                               exact_median=cfg["exact_median"],
                               mean_se=mean_se if cfg["mean_uncertainty"] else None,
                               mean_corr=mean_corr, div_lr=d_all, target_basis=basis)

    results = {s.key: sim_all(targets[s.key], mean_block, np.random.default_rng(cfg["seed"]))
               for s in scen}  # common random numbers: every scenario uses the same seed

    stamp(pd.DataFrame([{"scenario": names[s["key"]], "key": s["key"],
                         **{f"target_{k}": t for k, t in zip(keys, targets[s["key"]])},
                         "source": s.get("source", "")} for s in cfg["scenarios"]]),
          **meta).to_csv(out / "scenarios.csv", index=False)
    horizons = reporting_horizons(horizon, cfg["report_step_years"])
    tables = []
    for j, k in enumerate(keys):
        sims = {s: r.price[:, :, j] for s, r in results.items()}
        tables.append(stamp(percentile_table(sims, names, start[j], dates, horizons),
                            asset=k, return_basis="price"))
        if mkt.has_div[k] and mkt.div_lr is not None:
            sims_tr = {s: r.total[:, :, j] for s, r in results.items()}
            tables.append(stamp(percentile_table(sims_tr, names, start[j], dates, horizons),
                                asset=k, return_basis="total"))
    table = stamp(pd.concat(tables, ignore_index=True), **meta)
    table.to_csv(out / "projection_percentiles.csv", index=False, float_format="%.4f")
    pd.set_option("display.width", 240)
    pd.set_option("display.max_columns", 20)
    show = sorted({horizons[(len(horizons) - 1) // 2], horizon})
    say("\n", table[table.horizon_years.isin(show)][
        ["asset", "return_basis", "scenario", "horizon_years", "level_p5", "level_p50", "mean_level",
         "level_p95", "cagr_p5", "cagr_p50", "cagr_p95", "prob_below_start",
         "median_max_dd"]].round(3).to_string(index=False))

    rc = cfg["retirement"]
    if horizon >= rc["target_age"] - rc["current_age"]:
        rows = []
        for s, r in results.items():
            o = retirement_outcome(r.price[:, ::12, 0], rc["current_age"], rc["target_age"],
                                   rc["withdrawal_rate"], rc["inflation"])
            rows.append({"scenario": names[s], "current_age": rc["current_age"], "target_age": rc["target_age"],
                         "withdrawal_rate": rc["withdrawal_rate"], "inflation": rc["inflation"],
                         **{k: v for k, v in o.items() if k != "run_out_age_by_path"}})
            say(f"Retirement ({names[s]}): money lasts to {rc['target_age']} in {o['prob_last_to_end_age']:.1%} of paths; "
                f"median-path run-out age {o['median_path_run_out_age']:.0f}"
                if o["median_path_run_out_age"] == o["median_path_run_out_age"] else
                f"Retirement ({names[s]}): money lasts to {rc['target_age']} in {o['prob_last_to_end_age']:.1%} of paths; "
                f"median path does not run out; among failures the median run-out age is "
                f"{o['median_run_out_age_if_fails']:.0f}")
        stamp(pd.DataFrame(rows), **meta).to_csv(out / "retirement_outcome.csv", index=False, float_format="%.4f")
    else:
        say(f"Retirement check skipped: horizon {horizon}y is shorter than {rc['target_age'] - rc['current_age']}y")

    sims0 = {s: r.price[:, :, 0] for s, r in results.items()}
    sims0_tr = ({s: r.total[:, :, 0] for s, r in results.items()}
                if mkt.has_div[k0] and mkt.div_lr is not None else {})
    for j, k in enumerate(keys):
        f, w = write_future_prices({s: r.price[:, :, j] for s, r in results.items()}, slugs, dates,
                                   out, k, cfg["save_paths_for"], cfg["n_saved_paths"], "prices",
                                   {**meta, "return_basis": "price"})
        if j == 0:
            future, wide = f, w
        if mkt.has_div[k] and mkt.div_lr is not None:
            write_future_prices({s: r.total[:, :, j] for s, r in results.items()}, slugs, dates, out,
                                k, cfg["save_paths_for"], cfg["n_saved_paths"], "totalreturn",
                                {**meta, "return_basis": "total"})
    say(f"\nFuture-price CSVs written ({len(future):,} rows in long file, {len(wide):,} rows in wide file)"
        + (f" for {n_assets} assets" if n_assets > 1 else "")
        + ("; total-return files too" if mkt.div_lr is not None else ""))

    corr = None
    if n_assets > 1:
        ref = next(iter(results.values()))
        corr = stamp(correlation_check(mkt.price_lr, ref.price), return_basis="price", **meta)
        corr.to_csv(out / "correlation_check.csv", index=False, float_format="%.4f")
        say("Cross-asset correlation (monthly log returns), historical vs simulated: "
            + "; ".join(f"{r.asset_1}/{r.asset_2} {r.historical_corr:.2f} vs {r.simulated_corr:.2f}"
                        for r in corr.itertuples()))

    port = run_portfolio(cfg, mkt, results, names, dates, horizons, meta, out, make_plots, say)

    if make_plots:
        hist_start = cfg["history_chart_start"]
        for j, k in enumerate(keys):
            sfx = "" if j == 0 else f"_{k}"
            h = mkt.px[k][mkt.px[k].index >= hist_start]
            plots.fig_fan({s: r.price[:, :, j] for s, r in results.items()}, names, dates, h,
                          f"{mkt.names[k]} price-index", f"price only; targets are {basis} CAGRs",
                          out, fname=f"fig4_projection_fan{sfx}.png")
            if mkt.has_div[k] and mkt.div_lr is not None:
                plots.fig_fan({s: r.total[:, :, j] for s, r in results.items()}, names, dates, h,
                              f"{mkt.names[k]} total-return value",
                              f"dividends reinvested, start = today's price level; targets are "
                              f"{basis} CAGRs", out, fname=f"fig4b_projection_fan_total_return{sfx}.png")
        plots.fig_terminal(sims0, names, start[0], dates, out)

    cal = None
    if calibrate:
        cal = run_calibration(cfg, scen, lr, div, basis, mean_block, meta, out, make_plots, say)
    if block_comparison:
        def sim_basis(s, b, rng):  # first asset, on the target basis
            res = sim_all(targets[s.key], b, rng)
            return (res.total if basis == "total" else res.price)[:, :, 0]
        run_block_comparison(cfg, lr, start[0], scen, names, horizons, arch_block, n_steps,
                             sim_basis, {**meta, "return_basis": basis}, out, make_plots, say)
    say("Done. All charts and CSVs written to", out)
    return {"px": px, "lr": lr, "div": div, "market": mkt, "results": results, "sims": sims0,
            "sims_total": sims0_tr, "dates": dates, "table": table, "start": start[0], "out": out,
            "month_info": month_info, "calibration": cal, "scenarios": scen, "meta": meta,
            "horizons": horizons, "correlation": corr, "portfolio": port, "targets": targets}


def run_portfolio(cfg, mkt, results, names, dates, horizons, meta, out, make_plots, say):
    pc = cfg["portfolio"]
    if not pc.get("weights"):
        return None
    w = pc["weights"]
    unknown = set(w) - set(mkt.keys)
    if unknown:
        raise ValueError(f"portfolio weights for unknown assets: {sorted(unknown)}")
    weights = np.array([float(w.get(k, 0.0)) for k in mkt.keys])
    every = REBALANCE[pc["rebalance"]] if isinstance(pc["rebalance"], str) else int(pc["rebalance"])
    # use total-return levels where dividends are known, else price levels (stated in the files)
    use_tr = {k: bool(mkt.has_div[k] and mkt.div_lr is not None) for k in mkt.keys}
    port_basis = ", ".join(f"{k}:{'total' if use_tr[k] else 'price'}" for k in mkt.keys)
    v0 = float(pc["start_value"])
    sims = {}
    for s, r in results.items():
        lv = np.stack([(r.total if use_tr[k] else r.price)[:, :, j] for j, k in enumerate(mkt.keys)],
                      axis=2)
        sims[s] = portfolio_paths(lv, weights, every, v0)
    wtxt = ", ".join(f"{k} {x:.0%}" for k, x in zip(mkt.keys, weights))
    pmeta = {**meta, "portfolio_weights": wtxt, "rebalance": pc["rebalance"],
             "asset_return_basis": port_basis}
    tab = stamp(percentile_table(sims, names, v0, dates, horizons), **pmeta)
    tab.to_csv(out / "portfolio_percentiles.csv", index=False, float_format="%.4f")
    rows = []
    for s, V in sims.items():
        q = np.percentile(V, PCTS, axis=0)
        rows.append(pd.DataFrame({"date": dates.date, "scenario": s,
                                  **{f"p{p}": q[i] for i, p in enumerate(PCTS)},
                                  "mean": V.mean(axis=0)}))
    stamp(pd.concat(rows, ignore_index=True), **pmeta).to_csv(
        out / "portfolio_future_values.csv", index=False, float_format="%.4f")
    last = tab[tab.horizon_years == horizons[-1]]
    say(f"Portfolio ({wtxt}; rebalance {pc['rebalance']}; {port_basis}): "
        + "; ".join(f"{r.scenario} median {r.level_p50:,.1f} [p5 {r.level_p5:,.1f}, p95 {r.level_p95:,.1f}]"
                    for r in last.itertuples()))
    if make_plots:
        plots.fig_fan(sims, names, dates, pd.Series(dtype=float), "Portfolio",
                      f"{wtxt}, rebalance {pc['rebalance']}", out, fname="fig8_portfolio_fan.png")
    return {"sims": sims, "table": tab, "weights": weights}


def run_calibration(cfg, scen, lr, div, basis, mean_block, meta, out, make_plots, say):
    c = cfg["calibration"]
    prior = next(s.target for s in scen if s.key == c["prior_scenario"])
    if prior is None:
        return None
    if basis == "total":  # calibration runs on price returns: convert the prior to price basis
        prior = float(np.expm1(12 * (np.log1p(prior) / 12 - div.mean())))
    cal = walk_forward_pit(lr, c["horizon_years"], mean_block, prior, c["shrink_weight"],
                           c["n_paths"], c["min_history_months"],
                           np.random.default_rng(cfg["seed"] + 1))
    stamp(cal, return_basis="price", **meta).to_csv(out / "calibration_check.csv", index=False,
                                                    float_format="%.4f")
    tag = f"{prior * 100:g}pct"
    cols = {"raw": ("Raw Historical Drift", "pit_raw_history"),
            "shrunk": ("Bayes-Stein Shrunk Drift", f"pit_shrunk_{tag}"),
            "raw_unc": ("Raw + mean uncertainty", "pit_raw_history_unc"),
            "shrunk_unc": ("Shrunk + mean uncertainty", f"pit_shrunk_{tag}_unc")}
    if len(cal):
        say(f"\nWalk-Forward Calibration ({len(cal)} overlapping {c['horizon_years']}y windows, "
            f"{cal.origin.min()}-{cal.origin.max()} origins):")
        for label, col in cols.values():
            p = cal[col]
            say(f"  - {label:<26}: inside 10-90% band {coverage(p, .1, .9):.0%} (ideal 80%), "
                f"inside 5-95% {coverage(p, .05, .95):.0%} (ideal 90%), mean PIT {p.mean():.2f}")
        if make_plots:
            plots.fig_calibration(cal, cols, coverage, c["horizon_years"], out)
    else:
        say(f"\nWalk-forward calibration skipped: no year-end origin has {c['min_history_months']} "
            f"months of history and {c['horizon_years']} years of future data.")
    return cal


def run_block_comparison(cfg, lr, start, scen, names, horizons, arch_block, n_steps, sim, meta, out,
                         make_plots, say):
    bc = cfg["block_comparison"]
    blocks = {f"{b:g}": float(b) for b in bc["blocks"]}
    blocks[f"arch_{arch_block:.1f}"] = arch_block
    df = compare_block_lengths(sim, scen, blocks, bc["seeds"], start, horizons)
    stamp(df, **meta).to_csv(out / "block_length_comparison.csv", index=False, float_format="%.6f")
    summ = summarise(df, bc["reference_block"])
    stamp(summ, **meta).to_csv(out / "block_length_comparison_summary.csv", index=False,
                               float_format="%.6f")
    xc = pd.concat([crosscheck_with_arch(lr.values - lr.values.mean(), b, n_steps,
                                         bc["crosscheck_reps"], cfg["seed"]).assign(mean_block=b)
                    for b in blocks.values()], ignore_index=True)
    stamp(xc, return_basis="price (demeaned)").to_csv(out / "block_length_crosscheck_arch.csv",
                                                      index=False, float_format="%.6f")
    ctrl = shuffled_control(lr.values, {"1": 1.0, **blocks}, bc["control_paths"], n_steps,
                            cfg["seed"], bc["control_perms"])
    stamp(ctrl, return_basis="price (demeaned)").to_csv(out / "block_length_control_shuffled.csv",
                                                        index=False, float_format="%.6f")
    say(f"\nBlock-length comparison: {len(blocks)} block lengths x {len(bc['seeds'])} seeds x "
        f"{len(scen)} scenarios -> block_length_comparison*.csv")
    if make_plots:
        plot_comparison(summ, horizons[-1], names, out, "fig7_block_length_comparison.png")
    return df, summ, xc


def _block_arg(v):
    return None if v is None else ("auto" if v == "auto" else float(v))


def config_from_args(a: argparse.Namespace) -> dict:
    asset_over = {k: v for k, v in {"csv": a.csv, "tr_csv": a.tr_csv,
                                    "dividend_source": a.dividend_source,
                                    "dividend_accessed": a.dividend_accessed}.items() if v is not None}
    cfg = load_config(a.config, out_dir=a.out_dir, seed=a.seed, n_paths=a.n_paths,
                      horizon_years=a.horizon_years, mean_block=_block_arg(a.mean_block),
                      calendar_backend=a.calendar_backend, target_basis=a.target_basis)
    cfg["assets"][0].update(asset_over)
    return cfg


def main(argv=None) -> dict:
    a = parse_args(argv)
    return run(config_from_args(a), make_plots=not a.no_plots, calibrate=not a.no_calibration,
               block_comparison=a.block_comparison)
