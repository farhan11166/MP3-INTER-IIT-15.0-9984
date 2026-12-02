"""Bad-year scenarios and a Monte Carlo for the CI vs PI projection. Needs no market data.

The base scenario gives the average yearly EQUITY rate (for example 5.5%). These helpers turn it into a yearly
path with bad years in it, always keeping the compound average of the path equal to that rate:

    early_bad_years(scenario, years)         the first years are bad, then steady growth (deterministic)
    random_bad_years(scenario, years, seed)  one random draw of bad years and ordinary-year wobble
    monte_carlo(client, current, proposed, scenario, ...)   many random draws, CI and PI on the SAME paths

A bad year loses a random amount inside `bad_range` (default -10% to -21%, the 1927-2025 US market average is
-21%; any range between -1% and just short of -100% is allowed). By default a year is bad with probability
1 in 6.6, the share of calendar years the US market lost 10% or more. Only the EQUITY class gets the path; other
classes keep their scenario rate. A rate given for a single asset_type or holding id is not changed.
"""
from __future__ import annotations
import math
import random
import statistics
from projection import check_client, funding_shortfall_age, run, run_options

BAD_YEAR_PROB = 1 / 6.6
BAD_YEAR_RANGE = (-0.21, -0.10)  # (worst, mildest)
NORMAL_YEAR_SD = 0.10


def _check_range(bad_range) -> tuple[float, float]:
    lo, hi = sorted(float(x) for x in bad_range)
    if not (-1 < lo and hi < 0):
        raise ValueError("a bad year must lose between 0% and 100% (for example -0.01 to -0.5)")
    return lo, hi


def _base_rate(scenario: dict) -> float:
    return float((scenario.get("rates") or {}).get("EQUITY", 0.055))


def _horizon(client: dict) -> int:
    return max(1, max(90, *client["eval_ages"]) - int(client["current_age"]))


def _with_path(scenario: dict, path: list[float], label: str) -> dict:
    name = scenario.get("name") or "Base"
    return {**scenario, "name": f"{name}: {label}", "paths": {**(scenario.get("paths") or {}), "EQUITY": path}}


def _fill(rate: float, years: int, bad: dict[int, float], wobble: list[float] | None = None) -> list[float]:
    """Yearly rates: the given bad years, and an ordinary level that keeps the compound average at `rate`."""
    ordinary_years = years - len(bad)
    if ordinary_years <= 0:
        return [bad[i] for i in range(years)]
    level = (years * math.log1p(rate) - sum(math.log1p(v) for v in bad.values())) / ordinary_years
    return [bad[i] if i in bad else math.expm1(level + (wobble[i] if wobble else 0.0)) for i in range(years)]


def early_bad_years(scenario: dict, years: int, n_bad: int = 2, size: float = BAD_YEAR_RANGE[0]) -> dict:
    """The first `n_bad` years each lose `size`; the rest grow steadily so the compound average is unchanged."""
    _check_range((size, size))
    if not 0 <= n_bad < years:
        raise ValueError("n_bad must be at least 0 and below the number of years")
    path = _fill(_base_rate(scenario), years, {i: size for i in range(n_bad)})
    return _with_path(scenario, path, f"{n_bad} bad years first")


def _draw(rate: float, years: int, rng: random.Random, bad_prob: float, bad_range, normal_sd: float):
    """(yearly rates, number of bad years)"""
    lo, hi = bad_range
    mean_bad = sum(math.log1p(lo + (hi - lo) * i / 100) for i in range(101)) / 101
    level = (math.log1p(rate) - bad_prob * mean_bad) / (1 - bad_prob)  # the average year earns the rate
    path, n_bad = [], 0
    for _ in range(years):
        if rng.random() < bad_prob:
            path.append(rng.uniform(lo, hi))
            n_bad += 1
        else:
            path.append(math.expm1(level + rng.gauss(0.0, normal_sd)))
    return path, n_bad


def random_bad_years(scenario: dict, years: int, seed: int = 7, bad_prob: float = BAD_YEAR_PROB,
                     bad_range=BAD_YEAR_RANGE, normal_sd: float = NORMAL_YEAR_SD) -> dict:
    """One random draw. Bad years appear with probability `bad_prob` each year (zero bad years is possible)."""
    if not 0 <= bad_prob < 1:
        raise ValueError("bad_prob must be at least 0 and below 1")
    path, _ = _draw(_base_rate(scenario), years, random.Random(seed), bad_prob, _check_range(bad_range), normal_sd)
    return _with_path(scenario, path, "random bad years")


def _spread(values: list[float]) -> dict:
    q = statistics.quantiles(values, n=10, method="inclusive") if len(values) > 1 else [values[0]] * 9
    return {"p10": q[0], "median": statistics.median(values), "p90": q[-1]}


def monte_carlo_options(client: dict, current_portfolio: list[dict], options: dict[str, list[dict]], scenario: dict,
                        n_draws: int = 200, seed: int = 7, bad_prob: float = BAD_YEAR_PROB,
                        bad_range=BAD_YEAR_RANGE, normal_sd: float = NORMAL_YEAR_SD) -> dict:
    """Run plain CI and every proposed option on the same `n_draws` random bad-year paths (paired).

    All EQUITY holdings share one bad-year path in each draw.

    Returns the spread of after-tax wealth at each evaluation age for CI and for each option, how often each
    option is ahead of CI, and how often the money lasts through age 90."""
    if n_draws < 1:
        raise ValueError("n_draws must be at least 1")
    if not options:
        raise ValueError("Give at least one proposed option")
    if not 0 <= bad_prob < 1:
        raise ValueError("bad_prob must be at least 0 and below 1")
    bad_range = _check_range(bad_range)
    client = check_client(client)
    years, rng = _horizon(client), random.Random(seed)
    ages = client["eval_ages"]
    ci = {a: [] for a in ages}
    ci_lasts = 0
    seen = {name: {"wealth": {a: [] for a in ages}, "gain": {a: [] for a in ages}, "ahead": {a: 0 for a in ages},
                   "lasts": 0} for name in options}
    bad_counts = []
    for _ in range(n_draws):
        path, n_bad = _draw(_base_rate(scenario), years, rng, bad_prob, bad_range, normal_sd)
        draw = _with_path(scenario, path, "draw")
        bad_counts.append(n_bad)
        blocks = run_options(client, current_portfolio, options, [draw])  # CI is projected once for all options
        for k, name in enumerate(options):
            block = blocks[name]["scenarios"][0]
            if k == 0:  # CI is the same in every run of this draw
                for a in ages:
                    ci[a].append(block["strategies"]["CI"]["ages"][a]["after_tax_wealth"])
                ci_lasts += funding_shortfall_age(block["strategies"]["CI"]["first_shortfall_age"],
                                                 client["current_age"]) is None
            got = seen[name]
            for a in ages:
                got["wealth"][a].append(block["strategies"]["PI"]["ages"][a]["after_tax_wealth"])
                got["gain"][a].append(block["comparison"][a]["difference_after_tax"])
                got["ahead"][a] += block["comparison"][a]["pi_beats_ci"]
            got["lasts"] += funding_shortfall_age(block["strategies"]["PI"]["first_shortfall_age"],
                                                client["current_age"]) is None
    return {
        "draws": n_draws, "average_bad_years": sum(bad_counts) / n_draws, "draws_with_no_bad_year": bad_counts.count(0),
        "settings": {"bad_year_probability": bad_prob, "bad_range": list(bad_range), "normal_year_sd": normal_sd,
                     "average_equity_rate": _base_rate(scenario),},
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
                n_draws: int = 200, seed: int = 7, bad_prob: float = BAD_YEAR_PROB, bad_range=BAD_YEAR_RANGE,
                normal_sd: float = NORMAL_YEAR_SD) -> dict:
    """One proposal against CI, paired on the same random paths (see monte_carlo_options)."""
    out = monte_carlo_options(client, current_portfolio, {"PI": proposed_portfolio}, scenario, n_draws, seed,
                              bad_prob, bad_range, normal_sd)
    pi = out["options"]["PI"]
    return {"draws": out["draws"], "average_bad_years": out["average_bad_years"],
            "draws_with_no_bad_year": out["draws_with_no_bad_year"], "settings": out["settings"],
            "ages": {a: {"CI": out["CI"]["ages"][a], "PI": v["wealth"], "pi_minus_ci": v["pi_minus_ci"],
                         "prob_pi_ahead": v["prob_ahead_of_ci"]} for a, v in pi["ages"].items()},
            "prob_money_lasts": {"CI": out["CI"]["prob_money_lasts"], "PI": pi["prob_money_lasts"]}}
