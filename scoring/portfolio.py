"""Portfolio score = 60% value-weighted asset scores + 40% simulation (money lasting, liquidity margin).

Also: how steady the score is across batches of draws, and a dollar breakdown of why an option differs from CI.
Nothing in projections/new or server/ is changed; this module only calls them."""
from __future__ import annotations

import random
import statistics

from . import config as C
from .asset_score import score_asset
from .rates import client_rates
from backtest.registry import Registry
from core.retirement_rule import SURVIVAL_AGE, last_funded_age
from assets import ASSET_TYPES, normalise, scenario_rate
from projection import build_portfolio, check_client, funding_shortfall_age, run_options
from scenarios import (BAD_YEAR_PROB, BAD_YEAR_RANGE, NORMAL_YEAR_SD, CI_NAME, _base_rate, _check_range,
                       _draw, _horizon, _with_path)


def resolve(current: list[dict], plan: list[dict] | None, age: int) -> list[dict]:
    """The holdings a portfolio has after day one, exactly as the projection engine builds them: kept holdings with
    their changed fees, purchases after their costs, and money left over held as cash. Each spec carries its
    value, its cost basis (`_basis`) and, for a new purchase, `_new`."""
    positions, _ = build_portfolio(current, plan, age, gross=False)
    bought = {normalise(raw, proposed=True)["id"] for raw in (plan or []) if raw.get("keep") is None}
    return [{**p.spec, "value": p.value, "_basis": p.basis, **({"_new": True} if p.spec["id"] in bought else {})}
            for p in positions]


def score_assets(specs: list[dict], scenario: dict, annual_need: float = 0.0,
                 rates: dict | None = None, *, market=None) -> tuple[list[dict], float]:
    """(per-holding scores, their value-weighted average). Holdings with no money in them are left out. Each score
    uses the holding's own amount, share of the portfolio, account and cost basis."""
    held = [s for s in specs if s["value"] > 0]
    total = sum(s["value"] for s in held)
    rows = [score_asset(s, ASSET_TYPES[s["asset_type"]], scenario_rate(s, scenario), share=s["value"] / total,
                        annual_need=annual_need, rates=rates, market=market) for s in held]
    return rows, sum(r["points_contributed"] for r in rows)


def _lasting_credit(first_shortfall: int | None, start: int, end: int) -> float:
    """1 if the money lasts. Otherwise the share of the retirement years it covered, so 82 beats 75."""
    if first_shortfall is None:
        return 1.0
    return max(0.0, min(1.0, (first_shortfall - start) / max(1, end - start)))


def _margin(strategy: dict, start: int, rate: float) -> float:
    """Retirement-year income margin at the entered withdrawal benchmark."""
    row = next((r for r in strategy["yearly"] if r["age"] == start), None)
    if not row or row["spending"] <= 0:
        return C.LIQUIDITY_FULL
    return (row["wealth_start"] * rate + row["guaranteed_income"]) / row["spending"] - 1


def _simulation_part(credits: list[float], margins: list[float]) -> float:
    liquidity = max(0.0, min(1.0, statistics.median(margins) / C.LIQUIDITY_FULL))
    return 100 * (C.LASTING_SHARE * statistics.fmean(credits) + C.LIQUIDITY_SHARE * liquidity)


def _combine(asset_part: float, sim_part: float, prob_lasts: float) -> float:
    score = _raw(asset_part, sim_part)
    return min(score, C.FAIL_CAP) if prob_lasts < C.FAIL_CAP_BELOW else score


def _raw(asset_part: float, sim_part: float) -> float:
    return C.ASSET_SHARE * asset_part + C.SIMULATION_SHARE * sim_part


def _split(items: list, parts: int) -> list[list]:
    size = max(1, len(items) // parts)
    groups = [items[i * size:(i + 1) * size] for i in range(parts - 1)] + [items[(parts - 1) * size:]]
    return [g for g in groups if g]


def score_portfolios(client: dict, current: list[dict], options: dict[str, list[dict]], scenario: dict,
                     n_draws: int = 100, seed: int = 7, bad_prob: float = BAD_YEAR_PROB,
                     bad_range=BAD_YEAR_RANGE, normal_sd: float = NORMAL_YEAR_SD) -> dict:
    """Score the current portfolio and every option on the same random bad-year draws."""
    if n_draws < C.BATCHES:
        raise ValueError(f"n_draws must be at least {C.BATCHES}")
    if not options:
        raise ValueError("Give at least one proposed option")
    if CI_NAME in options:
        raise ValueError(f"Option name {CI_NAME!r} is reserved for the current portfolio")
    bad_range = _check_range(bad_range)
    client = check_client(client)
    years, rng = _horizon(client), random.Random(seed)
    start = max(client["retirement_age"], client["current_age"])
    end = last_funded_age(client["current_age"], SURVIVAL_AGE) + 1
    rate = client["withdrawal_rate_rule"]
    rate = C.WITHDRAWAL_RATE if rate is None else rate
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 <= rate <= 1:
        raise ValueError("withdrawal_rate_rule must be between 0 and 1")
    last_age = max(client["eval_ages"])
    names = list(options)
    track = {n: {"credit": [], "margin": [], "gap": [], "why": [], "lasts": 0, "fail_ages": [], "wealth": []}
             for n in (CI_NAME, *names)}
    for _ in range(n_draws):
        path, _bad = _draw(_base_rate(scenario), years, rng, bad_prob, bad_range, normal_sd)
        draw = _with_path(scenario, path, "draw")
        blocks = run_options(client, current, options, [draw])  # the current portfolio is projected once for all options
        for k, name in enumerate(names):
            block = blocks[name]["scenarios"][0]
            ci, pi = block["strategies"]["CI"], block["strategies"]["PI"]
            parts = ((CI_NAME, ci), (name, pi)) if k == 0 else ((name, pi),)
            for label, strat in parts:
                t = track[label]
                failure = funding_shortfall_age(strat["first_shortfall_age"], client["current_age"])
                t["credit"].append(_lasting_credit(failure, start, end))
                t["margin"].append(_margin(strat, start, rate))
                t["lasts"] += failure is None
                if failure is not None:
                    t["fail_ages"].append(failure)
                t["wealth"].append(strat["ages"][last_age]["after_tax_wealth"])
            a_ci, a_pi = ci["ages"][last_age], pi["ages"][last_age]
            gross = a_pi["gross_wealth"] - a_ci["gross_wealth"]
            net = a_pi["wealth"] - a_ci["wealth"]
            total = a_pi["after_tax_wealth"] - a_ci["after_tax_wealth"]
            switch_cost = pi["day1_charges"]["exit_and_surrender"] + pi["day1_charges"]["purchase_fees"]
            track[name]["why"].append({
                # three exact, additive lines (the engine's own gross, net and after-tax wealth at the last age)
                "market_difference_before_any_cost": gross,
                "fees_switch_cost_and_tax_paid_along_the_way": net - gross,
                "tax_owed_if_cashed_out": total - net,
                "total": total,
                # memo lines: dollars paid, not additive with the lines above (growth on them is inside the lines)
                "memo_switch_cost_paid_on_day_one": switch_cost,
                "memo_extra_yearly_fees_paid": (a_pi["cumulative_fees_and_charges"]
                                                - a_ci["cumulative_fees_and_charges"]) - switch_cost,
                "memo_extra_tax_paid": a_pi["cumulative_taxes"] - a_ci["cumulative_taxes"]})
            track[name]["gap"].append(total)

    out = {"current": {}, "options": {}}
    ranking = []
    age0 = client["current_age"]
    market = Registry()
    rates = client_rates(client, resolve(current, None, age0))  # the client's own tax rates, the same for every portfolio
    for label, specs in ((CI_NAME, resolve(current, None, age0)), *((n, resolve(current, options[n], age0)) for n in names)):
        rows, asset_part = score_assets(specs, scenario, float(client["annual_income_need"]), rates, market=market)
        t = track[label]
        batch_scores = [_combine(asset_part, _simulation_part(c, m), sum(x == 1.0 for x in c) / len(c))
                        for c, m in zip(_split(t["credit"], C.BATCHES), _split(t["margin"], C.BATCHES))]
        raw_batches = [_raw(asset_part, _simulation_part(c, m))      # the same batches before the cap at 40
                       for c, m in zip(_split(t["credit"], C.BATCHES), _split(t["margin"], C.BATCHES))]
        prob = t["lasts"] / n_draws
        sim_part = _simulation_part(t["credit"], t["margin"])
        entry = {"score": _combine(asset_part, sim_part, prob), "uncapped_score": _raw(asset_part, sim_part),
                 "capped": prob < C.FAIL_CAP_BELOW,
                 "asset_part": asset_part, "simulation_part": sim_part,
                 "score_range": [min(batch_scores), max(batch_scores)],
                 "score_range_before_cap": [min(raw_batches), max(raw_batches)], "assets": rows,
                 "prob_money_lasts": prob,
                 "average_failure_age": statistics.fmean(t["fail_ages"]) if t["fail_ages"] else None,
                 "p10_after_tax_wealth": statistics.quantiles(t["wealth"], n=10, method="inclusive")[0],
                 "median_liquidity_margin": statistics.median(t["margin"]), "_batches": batch_scores, "_raw_batches": raw_batches}
        ranking.append((label, entry))
    ci_entry = dict(ranking)[CI_NAME]
    for label, entry in ranking:
        if label == CI_NAME:
            out["current"] = entry
            continue
        why = track[label]["why"]
        entry["points_above_current"] = entry["score"] - ci_entry["score"]
        # before the cap at 40, so that options can be told apart when the money runs out in most runs of all of them
        entry["points_above_current_before_cap"] = entry["uncapped_score"] - ci_entry["uncapped_score"]
        entry["batches_better_than_current"] = sum(a > b for a, b in zip(entry["_raw_batches"], ci_entry["_raw_batches"]))
        entry["batches"] = len(entry["_batches"])
        entry["why"] = {k: statistics.fmean(w[k] for w in why) for k in why[0]}
        entry["why"]["bad_run_total_10th_percentile"] = statistics.quantiles(track[label]["gap"], n=10, method="inclusive")[0]
        out["options"][label] = entry
    for entry in (out["current"], *out["options"].values()):
        entry.pop("_batches", None)
        entry.pop("_raw_batches", None)
    out["ranking"] = [n for n, _ in sorted(ranking, key=lambda r: (-r[1]["score"], -r[1]["uncapped_score"]))]
    out["draws"] = n_draws
    out["tax_rates"] = {k: rates[k] for k in ("qualified", "ordinary", "collectibles", "note")}
    out["settings"] = {k: getattr(C, k) for k in ("ASSET_SHARE", "SIMULATION_SHARE", "LASTING_SHARE", "LIQUIDITY_SHARE",
                                                   "WINDOW_YEARS")}
    out["settings"].update(WITHDRAWAL_RATE=rate, SURVIVAL_AGE=SURVIVAL_AGE)
    return out
