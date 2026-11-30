"""The funded demo personas in data/sample_inputs/demos run through every route, and the underfunded one shows the warning."""
import json
from pathlib import Path

import pytest

from recommend.api import recommend_intake
from scoring.api import score_intake
from server import service

DEMOS = Path(__file__).resolve().parents[1] / "data" / "sample_inputs" / "demos"
FUNDED = ["d301_funded_pre_retiree", "d302_retired_with_annuity", "d303_early_retiree_annuity_penalty"]


def load(name, **extra):
    return {**json.loads((DEMOS / f"{name}.json").read_text(encoding="utf-8")), **extra}


@pytest.mark.parametrize("name", FUNDED)
def test_funded_demo_scores_are_not_capped_and_options_differ(name):
    out = score_intake(load(name, compare={"n_draws": 30}))
    assert not out["current"]["capped"] and out["current"]["prob_money_lasts"] >= 0.7
    assert 55 <= out["current"]["score"] <= 95
    assert len({round(o["score"], 1) for o in out["options"].values()} | {round(out["current"]["score"], 1)}) > 1


def test_underfunded_demo_shows_the_warning_and_still_separates_options():
    out = score_intake(load("d304_underfunded_on_purpose", compare={"n_draws": 30}))
    assert out["current"]["capped"] and out["current"]["score"] == 40 and out["current"]["prob_money_lasts"] < 0.5
    option = next(iter(out["options"].values()))
    assert option["points_above_current"] == 0 and option["points_above_current_before_cap"] != 0


@pytest.mark.slow
@pytest.mark.parametrize("name", FUNDED + ["d304_underfunded_on_purpose"])
def test_every_demo_runs_the_backtest_and_the_recommender(name):
    assert service.analyze(load(name))["status"] == "ok"
    out = recommend_intake(load(name, recommend={"draws_screen": 20, "draws_final": 30}))
    assert out["verdict"] in ("Switch", "Keep") and out["candidates"]


def test_demo_three_pays_the_early_penalty_on_the_annuity_and_demo_two_does_not():
    penalty = lambda name: max(r["day1_early_penalty_tax"] for r in service.analyze(load(name))["results"])  # noqa: E731
    assert penalty("d303_early_retiree_annuity_penalty") == pytest.approx(10000)   # 10% of a $100,000 gain at 57
    assert penalty("d302_retired_with_annuity") == 0                                # 67 years old
