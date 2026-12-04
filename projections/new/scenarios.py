"""Monte Carlo for the CI vs PI projection, on paths drawn from real history.

A `sampler(rng, years) -> ({key: [rate per year]}, bad years)` (server/history_mc.py) draws whole calendar years from
history, the same years for every asset, so each asset keeps its own distribution and the assets keep their real
co-movement. `monte_carlo_options` runs plain CI and every option on the SAME draws (paired).
"""
from __future__ import annotations
import random
import statistics
from projection import check_client, run_options


def _base_rate(scenario: dict) -> float:
    return float((scenario.get("rates") or {}).get("EQUITY", 0.08))


def _horizon(client: dict) -> int:
    return max(90, *client["eval_ages"]) - int(client["current_age"])


def _one_draw(scenario: dict, years: int, rng: random.Random, sampler) -> tuple[dict, int]:
    """(the scenario with this draw's paths, number of bad years in it)."""
    if sampler is None:
        raise ValueError("a history sampler is required (server.service.history_model)")
    paths, n_bad = sampler(rng, years)
    name = scenario.get("name") or "Base"
    return {**scenario, "name": f"{name}: history draw", "paths": {**(scenario.get("paths") or {}), **paths}}, n_bad


def draw_blocks(client: dict, current_portfolio: list[dict], options: dict[str, list[dict]], draws: list[dict]):
    """run_options for each draw, in order. With the server package present the draws are projected on several cores
    (server/parallel.py); the results are the same either way."""
    try:
        from server.parallel import draw_blocks as spread
    except ImportError:   # the engine used on its own
        return (run_options(client, current_portfolio, options, [draw]) for draw in draws)
    return spread(client, current_portfolio, options, draws)


def _spread(values: list[float]) -> dict:
    q = statistics.quantiles(values, n=10, method="inclusive") if len(values) > 1 else [values[0]] * 9
    return {"p10": q[0], "median": statistics.median(values), "p90": q[-1]}


def monte_carlo_options(client: dict, current_portfolio: list[dict], options: dict[str, list[dict]], scenario: dict,
                        n_draws: int = 200, seed: int = 7, sampler=None) -> dict:
    """Run plain CI and every proposed option on the same `n_draws` paths drawn from real history (paired).

    `sampler(rng, years) -> ({key: [rate per year]}, bad years)` comes from server/history_mc.py.

    Returns the spread of after-tax wealth at each evaluation age for CI and for each option, how often each
    option is ahead of CI, and how often the money lasts to the end."""
    if n_draws < 1:
        raise ValueError("n_draws must be at least 1")
    if not options:
        raise ValueError("Give at least one proposed option")
    client = check_client(client)
    years, rng = _horizon(client), random.Random(seed)
    ages = client["eval_ages"]
    ci = {a: [] for a in ages}
    ci_lasts = 0
    seen = {name: {"wealth": {a: [] for a in ages}, "gain": {a: [] for a in ages}, "ahead": {a: 0 for a in ages},
                   "lasts": 0} for name in options}
    # the draws are made first (they alone use the random numbers), then projected; CI is projected once per draw for all options
    drawn = [_one_draw(scenario, years, rng, sampler) for _ in range(n_draws)]
    bad_counts = [n_bad for _, n_bad in drawn]
    for blocks in draw_blocks(client, current_portfolio, options, [draw for draw, _ in drawn]):
        for k, name in enumerate(options):
            block = blocks[name]["scenarios"][0]
            if k == 0:  # CI is the same in every run of this draw
                for a in ages:
                    ci[a].append(block["strategies"]["CI"]["ages"][a]["after_tax_wealth"])
                ci_lasts += block["strategies"]["CI"]["first_shortfall_age"] is None
            got = seen[name]
            for a in ages:
                got["wealth"][a].append(block["strategies"]["PI"]["ages"][a]["after_tax_wealth"])
                got["gain"][a].append(block["comparison"][a]["difference_after_tax"])
                got["ahead"][a] += block["comparison"][a]["pi_beats_ci"]
            got["lasts"] += block["strategies"]["PI"]["first_shortfall_age"] is None
    return {
        "draws": n_draws, "average_bad_years": sum(bad_counts) / n_draws, "draws_with_no_bad_year": bad_counts.count(0),
        "settings": {"method": "history", "average_equity_rate": _base_rate(scenario)},
        "CI": {"ages": {a: _spread(ci[a]) for a in ages}, "prob_money_lasts": ci_lasts / n_draws},
        "options": {name: {"ages": {a: {"wealth": _spread(got["wealth"][a]), "pi_minus_ci": _spread(got["gain"][a]),
                                        "prob_ahead_of_ci": got["ahead"][a] / n_draws} for a in ages},
                           "prob_money_lasts": got["lasts"] / n_draws} for name, got in seen.items()},
    }


CI_NAME = "Current portfolio (no change)"


def rank_options(result: dict) -> dict:
    """List plain CI and every option, best first. Reliability: how often the money lasts (ties: the bad-luck
    10th percentile wealth at the last age). Profit: the sum over the evaluation ages of the median after-tax
    wealth. `overall` sorts by reliability, then profit."""
    last = max(next(iter(result["options"].values()))["ages"]) if result["options"] else None
    rows = [{"name": CI_NAME, "is_current": True, "prob_money_lasts": result["CI"]["prob_money_lasts"],
             "prob_ahead_of_ci": None, "median_wealth_last_age": result["CI"]["ages"][last]["median"],
             "p10_wealth_last_age": result["CI"]["ages"][last]["p10"],
             "profit": sum(v["median"] for v in result["CI"]["ages"].values())}]
    for name, o in result["options"].items():
        rows.append({"name": name, "is_current": False, "prob_money_lasts": o["prob_money_lasts"],
                     "prob_ahead_of_ci": o["ages"][last]["prob_ahead_of_ci"],
                     "median_wealth_last_age": o["ages"][last]["wealth"]["median"],
                     "p10_wealth_last_age": o["ages"][last]["wealth"]["p10"],
                     "profit": sum(v["wealth"]["median"] for v in o["ages"].values())})
    reliable = sorted(rows, key=lambda r: (-r["prob_money_lasts"], -r["p10_wealth_last_age"], -r["profit"]))
    profitable = sorted(rows, key=lambda r: -r["profit"])
    return {"overall": [r["name"] for r in reliable], "by_reliability": [r["name"] for r in reliable],
            "by_profit": [r["name"] for r in profitable],
            "table": [{**r, "reliability_rank": [x["name"] for x in reliable].index(r["name"]) + 1,
                       "profit_rank": [x["name"] for x in profitable].index(r["name"]) + 1} for r in reliable]}


def monte_carlo(client: dict, current_portfolio: list[dict], proposed_portfolio: list[dict], scenario: dict,
                n_draws: int = 200, seed: int = 7, sampler=None) -> dict:
    """One proposal against CI, paired on the same history draws (see monte_carlo_options)."""
    out = monte_carlo_options(client, current_portfolio, {"PI": proposed_portfolio}, scenario, n_draws, seed, sampler=sampler)
    pi = out["options"]["PI"]
    return {"draws": out["draws"], "average_bad_years": out["average_bad_years"],
            "draws_with_no_bad_year": out["draws_with_no_bad_year"], "settings": out["settings"],
            "ages": {a: {"CI": out["CI"]["ages"][a], "PI": v["wealth"], "pi_minus_ci": v["pi_minus_ci"],
                         "prob_pi_ahead": v["prob_ahead_of_ci"]} for a, v in pi["ages"].items()},
            "prob_money_lasts": {"CI": out["CI"]["prob_money_lasts"], "PI": pi["prob_money_lasts"]}}
