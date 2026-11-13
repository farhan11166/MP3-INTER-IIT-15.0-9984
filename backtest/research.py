"""Offline diagnostics for the repository's sample portfolios.

Run from the repository root with python -B -m backtest.research.
"""
import csv
import random
from dataclasses import replace
from datetime import date, timedelta
from math import prod
from pathlib import Path

from backtest.engine import RETAIN, max_drawdown, run_backtest
from backtest.market_data import MarketData
from backtest.runner import evaluate_client, load_clients

START = date(2016, 1, 1)
END = date(2025, 12, 31)
TOLERANCE = timedelta(days=7)
OUTPUT = Path(__file__).resolve().parent / "outputs" / "research"
MARKET = MarketData(offline=True)


def write(name, rows):
    with (OUTPUT / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run(client, sleeves, start, end, comparison, budget, taxes):
    return run_backtest(
        sleeves, MARKET, start, end, current_age=client.current_age,
        retirement_age=client.retirement_age, min_liquidity_buffer=client.liquidity,
        funding_budget=budget, comparison_holdings=comparison,
        gain_tax_rate=taxes[0], conversion_tax_rate=taxes[1],
    )


def covers(test, start, end):
    return test.dates[0] <= start + TOLERANCE and test.dates[-1] >= end - TOLERANCE


def measure(test, strategy, budget):
    current = test.portfolios["CI"]
    alternative = test.portfolios[strategy]
    relative = alternative.values[-1] / current.values[-1] - 1
    return {
        "actual_start": test.dates[0], "actual_end": test.dates[-1],
        "current_end": current.values[-1], "alternative_end": alternative.values[-1],
        "relative_terminal_wealth": relative,
        "day_one_cost": alternative.friction.total,
        "current_max_drawdown": max_drawdown([budget, *current.values]),
        "alternative_max_drawdown": max_drawdown([budget, *alternative.values]),
    }


def scenario_rows(client, sleeves, comparison, budget, full):
    base = (0.15, 0.24)
    for label, start, end in (
        ("covid_crash", date(2020, 2, 19), date(2020, 3, 23)),
        ("calendar_2022", date(2022, 1, 1), date(2022, 12, 31)),
        ("calendar_2023", date(2023, 1, 1), date(2023, 12, 31)),
    ):
        test = (run(client, sleeves, start, end, comparison, budget, base)
                if start + TOLERANCE >= full.dates[0] and end - TOLERANCE <= full.dates[-1] else None)
        if test is not None and covers(test, start, end):
            yield {"scenario": label, **measure(test, "PI", budget)}
        else:
            yield {"scenario": label, **dict.fromkeys(measure(full, "PI", budget), "")}
    no_expense = [
        replace(s, current=replace(s.current, expense_ratio=0),
                proposed=replace(s.proposed, expense_ratio=0))
        for s in sleeves
    ]
    for label, tested_sleeves, taxes in (
        ("full_baseline", sleeves, base),
        ("full_higher_tax_25_35", sleeves, (0.25, 0.35)),
        ("full_no_extra_expense_ratio", no_expense, base),
    ):
        test = run(client, tested_sleeves, START, END, comparison, budget, taxes)
        yield {"scenario": label, **measure(test, "PI", budget)}


def bootstrap_p001(client, sleeve):
    """Resample paired month-end fund returns on the same random blocks."""
    budget = sleeve.current.value
    test = run(client, [sleeve], START, END, (), budget, (0.15, 0.24))
    ci = test.portfolios["CI"].values
    pi = test.portfolios["PI"].values
    month_ends = {}
    for i, day in enumerate(test.dates):
        month_ends[day.year, day.month] = i
    ends = list(month_ends.values())
    pairs = [(ci[b] / ci[a], pi[b] / pi[a]) for a, b in zip(ends, ends[1:])]
    rng = random.Random(20261113)
    for block_length in (3, 6, 12):
        for trial in range(5000):
            index = rng.randrange(len(pairs))
            sampled = [pairs[index]]
            for _ in range(35):
                index = (rng.randrange(len(pairs)) if rng.random() < 1 / block_length
                         else (index + 1) % len(pairs))
                sampled.append(pairs[index])
            yield {
                "mean_block_months": block_length, "trial": trial + 1,
                "relative_terminal_wealth": (
                    pi[0] / ci[0] * prod(new / old for old, new in sampled) - 1
                ),
                "observed_monthly_returns": len(pairs),
                "day_one_cost": test.portfolios["PI"].friction.total,
            }


def main():
    rolling, forward, scenarios, bootstrap = [], [], [], []
    clients = load_clients(Path("data/sample_clients.csv"))
    for client in clients:
        proposal, = client.proposals
        sleeves = proposal.sleeves
        comparison = [s.proposed for s in sleeves if s.action != RETAIN]
        budget = max(sum(s.current.value for s in sleeves),
                     sum((s.current if s.action == RETAIN else s.proposed).value for s in sleeves))
        info = {"persona_id": client.persona_id}
        base = (0.15, 0.24)
        full = run(client, sleeves, START, END, comparison, budget, base)
        fallback_sources = {
            source for decision in full.decisions
            for source in (decision.current_source, decision.proposed_source)
            if not source.startswith(("cache:", "fixed:"))
        }
        if fallback_sources:
            raise SystemExit(
                f"{client.persona_id}: cache required for research. "
                f"Found fallback sources: {', '.join(sorted(fallback_sources))}. "
                "See backtest/RESEARCH.md for cache setup."
            )
        for year in range(2016, 2026):
            for month in (1, 4, 7, 10):
                start = date(year, month, 1)
                for horizon in (1, 3, 5):
                    end = date(year + horizon, month, 1) - timedelta(days=1)
                    if end > END or start + TOLERANCE < full.dates[0]:
                        continue
                    test = run(client, sleeves, start, end, comparison, budget, base)
                    if covers(test, start, end):
                        rolling.append({**info, "horizon_years": horizon, **measure(test, "PI", budget)})
        for year in range(2019, 2026):
            train_start, train_end = date(year - 3, 1, 1), date(year - 1, 12, 31)
            if train_start + TOLERANCE < full.dates[0]:
                continue
            train = run(client, sleeves, train_start, train_end, comparison, budget, base)
            if not covers(train, train_start, train_end):
                continue
            results, _ = evaluate_client(client, MARKET, train_start, train_end)
            choose_ri = results[-1]["recommendation_verdict"] == "RECOMMENDED"
            selected = {d.sleeve_id for d in train.decisions if choose_ri and d.approve_sleeve}
            frozen = [s if s.sleeve_id in selected else replace(s, action=RETAIN) for s in sleeves]
            # Execute at the first shared close of the next year.
            start, end = date(year, 1, 1), date(year, 12, 31)
            test = run(client, frozen, start, end, comparison, budget, base)
            if covers(test, start, end):
                forward.append({**info, "train_start": train.dates[0], "train_end": train.dates[-1],
                                "test_year": year, "selected_sleeves": ",".join(sorted(selected)),
                                **measure(test, "PI", budget)})
        scenarios.extend({**info, **row} for row in scenario_rows(client, sleeves, comparison, budget, full))
        if client.persona_id == "P001":
            sleeve = next(s for s in sleeves if s.sleeve_id == "SLV_01")
            bootstrap.extend(bootstrap_p001(client, sleeve))

    assert rolling and forward and len(scenarios) == len(clients) * 6 and len(bootstrap) == 15000
    assert all(row["train_end"] < row["actual_start"] for row in forward)
    assert all(row["relative_terminal_wealth"] == 0 for row in forward if not row["selected_sleeves"])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write("rolling.csv", rolling)
    write("forward.csv", forward)
    write("scenarios.csv", scenarios)
    write("bootstrap_p001.csv", bootstrap)
    print(f"Wrote {len(rolling)} rolling windows, {len(forward)} forward folds, "
          f"{len(scenarios)} scenario rows and {len(bootstrap)} bootstrap paths.")


if __name__ == "__main__":
    main()
