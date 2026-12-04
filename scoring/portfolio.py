"""Portfolio score = 50% value-weighted asset scores + 50% simulation (money lasting, liquidity margin, and the
median after-tax wealth at the last age). There is no cap: a plan whose money runs out loses its lasting, income
margin and wealth points inside the simulation half, which is penalty enough.

Also: how steady the score is across batches of draws, and a dollar breakdown of why an option differs from CI.
Nothing in projections/new or server/ is changed; this module only calls them."""
from __future__ import annotations

import math
import random
import statistics

from . import config as C
from .asset_score import score_asset
from .rates import client_rates
from assets import ASSET_TYPES, normalise, scenario_rate
from projection import build_portfolio, check_client
from scenarios import CI_NAME, _horizon, _one_draw, draw_blocks


def resolve(current: list[dict], plan: list[dict] | None, age: int) -> list[dict]:
    """The holdings a portfolio has after day one, exactly as the projection engine builds them: kept holdings with
    their changed fees, purchases after their costs, and money left over held as cash. Each spec carries its
    value, its cost basis (`_basis`) and, for a new purchase, `_new`."""
    positions, _ = build_portfolio(current, plan, age, gross=False)
    bought = {normalise(raw, proposed=True)["id"] for raw in (plan or []) if raw.get("keep") is None}
    return [{**p.spec, "value": p.value, "_basis": p.basis, **({"_new": True} if p.spec["id"] in bought else {})}
            for p in positions]


def score_assets(specs: list[dict], scenario: dict, annual_need: float = 0.0,
                 rates: dict | None = None, tolerance: float = 5) -> tuple[list[dict], float]:
    """(per-holding scores, their value-weighted average). Holdings with no money in them are left out. Each score
    uses the holding's own amount, share of the portfolio, account and cost basis."""
    held = [s for s in specs if s["value"] > 0]
    total = sum(s["value"] for s in held)
    rows = [score_asset(s, ASSET_TYPES[s["asset_type"]], scenario_rate(s, scenario), share=s["value"] / total,
                        annual_need=annual_need, rates=rates, tolerance=tolerance) for s in held]
    return rows, sum(r["points_contributed"] for r in rows)


def _lasting_credit(first_shortfall: int | None, start: int, end: int) -> float:
    """1 if the money lasts. Otherwise the share of the retirement years it covered, so 82 beats 75."""
    if first_shortfall is None:
        return 1.0
    return max(0.0, min(1.0, (first_shortfall - start) / max(1, end - start)))


def _margin(block: dict, client: dict, start: int) -> float:
    """(yearly payout the portfolio can sustain + guaranteed income) / spending need - 1, at retirement.

    Uses the simulated year nearest to `start`. A client at or past the last age has no simulated years, so the
    day-one snapshot is used."""
    index = (1 + float(block["inflation"])) ** (start - client["current_age"])
    need = float(client["annual_income_need"]) * index
    if need <= 0:
        return C.LIQUIDITY_FULL
    strategy = block["strategies"]["PI"]
    rows = strategy["yearly"]
    if rows:
        row = min(rows, key=lambda r: abs(r["age"] - start))
        wealth, guaranteed = row["wealth_start"], row["guaranteed_income"]
    else:
        snap = strategy["ages"][min(client["eval_ages"])]
        wealth, guaranteed = snap["wealth"], snap["guaranteed_income_this_year"]
    return (wealth * C.WITHDRAWAL_RATE + guaranteed) / need - 1


def _wealth_credit(wealth: float, need_at_last_age: float, start_wealth_at_last_age: float) -> float:
    """0..1: 1 - exp(-x / WEALTH_SCALE_YEARS), x = after-tax wealth at the last age in years of that year's spending
    need. Diminishing but never saturating, so a richer outcome always scores higher. With no spending need, x is
    the multiple of the portfolio's starting value (in that year's dollars) that is left, on the same curve."""
    if need_at_last_age > 0:
        x = wealth / need_at_last_age
    elif start_wealth_at_last_age > 0:
        x = wealth / start_wealth_at_last_age * C.WEALTH_SCALE_YEARS
    else:
        return 0.0
    return 1 - math.exp(-max(0.0, x) / C.WEALTH_SCALE_YEARS)


def _simulation_part(credits: list[float], margins: list[float], wealth_credits: list[float]) -> float:
    liquidity = max(0.0, min(1.0, statistics.median(margins) / C.LIQUIDITY_FULL))
    return 100 * (C.LASTING_SHARE * statistics.fmean(credits) + C.LIQUIDITY_SHARE * liquidity
                  + C.WEALTH_SHARE * statistics.median(wealth_credits))


def _combine(asset_part: float, sim_part: float) -> float:
    return C.ASSET_SHARE * asset_part + C.SIMULATION_SHARE * sim_part


def _split(items: list, parts: int) -> list[list]:
    size = max(1, len(items) // parts)
    groups = [items[i * size:(i + 1) * size] for i in range(parts - 1)] + [items[(parts - 1) * size:]]
    return [g for g in groups if g]


def _history_sampler(current, options, scenario):
    from server.service import history_model
    return history_model(current, options.values(), [scenario]).sampler(scenario)


def score_portfolios(client: dict, current: list[dict], options: dict[str, list[dict]], scenario: dict,
                     n_draws: int = 100, seed: int = 7, sampler=None) -> dict:
    """Score the current portfolio and every option on the same history draws (sampler: server/history_mc.py;
    built here when not given)."""
    if n_draws < C.BATCHES:
        raise ValueError(f"n_draws must be at least {C.BATCHES}")
    if not options:
        raise ValueError("Give at least one proposed option")
    client = check_client(client)
    sampler = sampler or _history_sampler(current, options, scenario)
    years, rng = _horizon(client), random.Random(seed)
    start, end = max(client["retirement_age"], client["current_age"]), max(90, *client["eval_ages"])
    last_age = max(client["eval_ages"])
    tolerance = float(client.get("risk_tolerance") or 5)
    names = list(options)
    start_wealth = sum(p.value for p in build_portfolio(current, None, client["current_age"], gross=False)[0])
    track = {n: {"credit": [], "margin": [], "gap": [], "why": [], "lasts": 0, "fail_ages": [], "wealth": [],
                 "wealth_credit": []} for n in (CI_NAME, *names)}
    # the draws are made first (they alone use the random numbers), then projected; the current portfolio is projected
    # once per draw for all options
    draws = [_one_draw(scenario, years, rng, sampler)[0] for _ in range(n_draws)]
    for blocks in draw_blocks(client, current, options, draws):
        for k, name in enumerate(names):
            block = blocks[name]["scenarios"][0]
            ci, pi = block["strategies"]["CI"], block["strategies"]["PI"]
            parts = ((CI_NAME, ci, "CI"), (name, pi, "PI")) if k == 0 else ((name, pi, "PI"),)
            for label, strat, key in parts:
                t = track[label]
                t["credit"].append(_lasting_credit(strat["first_shortfall_age"], start, end))
                t["margin"].append(_margin(block, client, start) if key == "PI" else _margin(
                    {**block, "strategies": {"PI": ci}}, client, start))
                t["lasts"] += strat["first_shortfall_age"] is None
                if strat["first_shortfall_age"] is not None:
                    t["fail_ages"].append(strat["first_shortfall_age"])
                t["wealth"].append(strat["ages"][last_age]["after_tax_wealth"])
                index = (1 + float(block["inflation"])) ** (last_age - client["current_age"])
                t["wealth_credit"].append(_wealth_credit(strat["ages"][last_age]["after_tax_wealth"],
                                                         float(client["annual_income_need"]) * index, start_wealth * index))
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
    rates = client_rates(client, resolve(current, None, age0))  # the client's own tax rates, the same for every portfolio
    for label, specs in ((CI_NAME, resolve(current, None, age0)), *((n, resolve(current, options[n], age0)) for n in names)):
        rows, asset_part = score_assets(specs, scenario, float(client["annual_income_need"]), rates, tolerance)
        t = track[label]
        batches = list(zip(_split(t["credit"], C.BATCHES), _split(t["margin"], C.BATCHES), _split(t["wealth_credit"], C.BATCHES)))
        batch_scores = [_combine(asset_part, _simulation_part(c, m, w)) for c, m, w in batches]
        prob = t["lasts"] / n_draws
        sim_part = _simulation_part(t["credit"], t["margin"], t["wealth_credit"])
        entry = {"score": _combine(asset_part, sim_part), "asset_part": asset_part, "simulation_part": sim_part,
                 "simulation_detail": {"lasting": statistics.fmean(t["credit"]),
                                       "liquidity": max(0.0, min(1.0, statistics.median(t["margin"]) / C.LIQUIDITY_FULL)),
                                       "wealth": statistics.median(t["wealth_credit"])},
                 "median_after_tax_wealth": statistics.median(t["wealth"]),
                 "score_range": [min(batch_scores), max(batch_scores)],
                 "assets": rows,
                 "prob_money_lasts": prob,
                 "average_failure_age": statistics.fmean(t["fail_ages"]) if t["fail_ages"] else None,
                 "p10_after_tax_wealth": statistics.quantiles(t["wealth"], n=10, method="inclusive")[0],
                 "median_liquidity_margin": statistics.median(t["margin"]), "_batches": batch_scores}
        ranking.append((label, entry))
    ci_entry = dict(ranking)[CI_NAME]
    for label, entry in ranking:
        if label == CI_NAME:
            out["current"] = entry
            continue
        why = track[label]["why"]
        entry["points_above_current"] = entry["score"] - ci_entry["score"]
        entry["batches_better_than_current"] = sum(a > b for a, b in zip(entry["_batches"], ci_entry["_batches"]))
        entry["batches"] = len(entry["_batches"])
        entry["why"] = {k: statistics.fmean(w[k] for w in why) for k in why[0]}
        entry["typical_gain"] = statistics.median(track[label]["gap"])   # the middle draw: a few extreme markets do not move it
        entry["why"]["bad_run_total_10th_percentile"] = statistics.quantiles(track[label]["gap"], n=10, method="inclusive")[0]
        out["options"][label] = entry
    for entry in (out["current"], *out["options"].values()):
        entry.pop("_batches", None)
    out["ranking"] = [n for n, _ in sorted(ranking, key=lambda r: -r[1]["score"])]
    out["draws"] = n_draws
    out["tax_rates"] = {k: rates[k] for k in ("qualified", "ordinary", "collectibles", "note")}
    out["settings"] = {k: getattr(C, k) for k in ("ASSET_SHARE", "SIMULATION_SHARE", "LASTING_SHARE", "LIQUIDITY_SHARE",
                                                   "WEALTH_SHARE", "WEALTH_SCALE_YEARS", "WITHDRAWAL_RATE",
                                                   "WINDOW_YEARS", "RETURN_FULL", "TOLERANCE_TILT")}
    out["settings"]["risk_tolerance"] = tolerance
    return out
