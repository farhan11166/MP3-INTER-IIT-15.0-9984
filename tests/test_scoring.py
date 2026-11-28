"""Asset scores, risk measures, the portfolio score and the new /api/score routes."""
import json
import math
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "projections" / "new"))

from assets import normalise  # noqa: E402
from scoring import asset_stats, config as C  # noqa: E402
from scoring.api import score  # noqa: E402
from scoring.asset_score import _scale, score_asset  # noqa: E402
from scoring.portfolio import _lasting_credit, score_portfolios  # noqa: E402

SAMPLE = json.loads((ROOT / "projections" / "new" / "sample_input.json").read_text())


def holding(**kw):
    return normalise({"id": "x", "asset_type": "STOCK", "value": 1000, **kw})


def test_measure_constant_growth_and_a_known_fall():
    flat = asset_stats.measure([100 * 1.01 ** i for i in range(61)])
    assert flat["volatility"] == pytest.approx(0, abs=1e-12)
    assert flat["drawdown"] == pytest.approx(0, abs=1e-12)
    assert flat["price_return"] == pytest.approx(1.01 ** 12 - 1)
    fall = asset_stats.measure([100, 120, 60, 90, 130])      # peak 120, trough 60: a 50% fall
    assert fall["drawdown"] == pytest.approx(0.5)
    r = [math.log(b / a) for a, b in zip([100, 120, 60, 90], [120, 60, 90, 130])]
    mean = sum(r) / 4
    sd = math.sqrt(sum((x - mean) ** 2 for x in r) / 3)
    assert fall["volatility"] == pytest.approx(sd * math.sqrt(12))


def test_risk_points_match_the_worked_example():
    assert _scale(0.168, C.VOL_ZERO, C.VOL_FULL, 15) == pytest.approx(11.6)
    assert _scale(0.242, C.DRAWDOWN_ZERO, 0.0, 15) == pytest.approx(8.95)
    assert _scale(0.05, C.VOL_ZERO, C.VOL_FULL, 15) == 15          # below the full-points level
    assert _scale(0.9, C.VOL_ZERO, C.VOL_FULL, 15) == 0


def test_history_is_used_blended_or_ignored_by_length(tmp_path, monkeypatch):
    monkeypatch.setattr(asset_stats, "DATA", tmp_path)
    (tmp_path / "stocks").mkdir()

    def write(ticker, months):
        lines = ["Date,Close"]
        for i in range(months + 1):
            y, m = divmod(2026 * 12 + 9 - (months - i), 12)
            lines.append(f"{y}-{m + 1:02d}-15,{100 * 1.005 ** i * (1.03 if i % 2 else 1)}")
        (tmp_path / "stocks" / f"{ticker}.csv").write_text("\n".join(lines))

    write("LONG", 125)
    write("MID", 60)
    write("TINY", 12)
    full = asset_stats.asset_risk("LONG", "STOCK", 0.07)
    assert full["source"].startswith("own history, 120 months") and "blended" not in full["source"]
    mid = asset_stats.asset_risk("MID", "STOCK", 0.07)
    assert "blended 50% own" in mid["source"]
    cvol, _ = asset_stats.CLASS_RISK["STOCK"]
    assert min(full["volatility"], cvol) < mid["volatility"] < max(full["volatility"], cvol) or mid["volatility"] == cvol
    tiny = asset_stats.asset_risk("TINY", "STOCK", 0.07)
    assert tiny["source"].startswith("assumed") and tiny["volatility"] == cvol and tiny["price_return"] == 0.07
    assert asset_stats.asset_risk("NOFILE", "STOCK", 0.07)["source"].startswith("assumed (no saved prices")


def test_asset_score_parts_for_different_kinds():
    cash = score_asset(holding(asset_type="MONEY_MARKET", income_yield=0.04), "CASH", 0.03)
    assert cash["points"]["risk"] == 25 and cash["points"]["access"] == 15 and not cash["measured"]
    locked = score_asset(holding(asset_type="FIXED_ANNUITY", expected_return=0.04,
                                 surrender_schedule=[0.07] * 7), "FIXED_ANNUITY", 0.04)
    assert locked["points"]["access"] == 0                           # 7 years left and a 7% charge
    freer = score_asset(holding(asset_type="FIXED_ANNUITY", expected_return=0.04,
                                surrender_schedule=[0.07, 0.06, 0.05, 0.04, 0.03, 0.02, 0.01], contract_year=6),
                        "FIXED_ANNUITY", 0.04)
    assert 0 < freer["points"]["access"] < 15 and freer["measures"]["lock_up_years_left"] == 2
    crypto = score_asset(holding(asset_type="CRYPTO"), "CRYPTO", 0.04)
    assert crypto["points"]["risk"] == 0
    cheap = score_asset(holding(asset_type="ETF", expense_ratio=0.0003, income_yield=0.013), "EQUITY", 0.055)
    dear = score_asset(holding(asset_type="ETF", expense_ratio=0.015, income_yield=0.013), "EQUITY", 0.055)
    assert cheap["points"]["cost"] > dear["points"]["cost"]
    assert cheap["score"] == pytest.approx(sum(cheap["points"][k] for k in ("return", "risk", "cost", "access", "transition", "concentration")))
    muni = score_asset(holding(asset_type="MUNICIPAL_BOND", income_yield=0.03), "BOND", 0.0)
    corp = score_asset(holding(asset_type="CORPORATE_BOND", income_yield=0.03), "BOND", 0.0)
    assert muni["points"]["cost"] > corp["points"]["cost"]


def test_score_depends_on_amount_share_cost_basis_and_account():
    stock = lambda share, **kw: score_asset(holding(asset_type="STOCK", **kw), "EQUITY", 0.055, share=share)  # noqa: E731
    # concentration: a stock that is a big share of the portfolio scores lower than a small one
    assert stock(0.05)["points"]["concentration"] == 10 and stock(0.50)["points"]["concentration"] == 0
    assert stock(0.05)["score"] > stock(0.30)["score"] > stock(0.50)["score"]
    # a diversified pool is not marked down for being all of the portfolio
    fund = score_asset(holding(asset_type="ETF"), "EQUITY", 0.055, share=1.0)
    assert fund["points"]["concentration"] == 10
    # cost to sell: the tax on a big gain lowers it; an IRA has no such tax; a loss or no basis costs nothing
    gain = stock(0.1, value=50000, cost_basis=10000)
    assert gain["measures"]["gain_share"] == pytest.approx(0.8)
    assert gain["measures"]["transition_cost"] == pytest.approx(0.8 * C.QUALIFIED_TAX)
    assert gain["points"]["transition"] < stock(0.1, value=50000, cost_basis=50000)["points"]["transition"] == 10
    assert stock(0.1, value=50000, cost_basis=10000, account="TRAD_IRA")["points"]["transition"] == 10
    assert stock(0.1, value=50000)["points"]["transition"] == 10
    # exit fee and the free-withdrawal share of a surrender charge are counted on the amount
    held = score_asset(holding(asset_type="FIXED_ANNUITY", surrender_schedule=[0.07], free_withdrawal_pct=0.10,
                               exit_fee_pct=0.01), "FIXED_ANNUITY", 0.04)
    assert held["measures"]["charge_on_selling"] == pytest.approx(0.07 * 0.9 + 0.01)
    # buying: the flat fee weighs more on a small purchase than a large one
    buy = lambda value: score_asset({**holding(asset_type="ETF", value=value, purchase_fee_pct=0.02,  # noqa: E731
                                               transaction_fee=50), "_new": True}, "EQUITY", 0.055, share=0.1)
    assert buy(2000)["measures"]["transition_cost"] == pytest.approx(0.02 + 50 / 2000)
    assert buy(2000)["points"]["transition"] < buy(100000)["points"]["transition"]
    # income inside an IRA is not taxed each year, so no tax drag
    taxable = score_asset(holding(asset_type="BOND_FUND", income_yield=0.04), "BOND", 0.0)
    ira = score_asset(holding(asset_type="BOND_FUND", income_yield=0.04, account="TRAD_IRA"), "BOND", 0.0)
    assert taxable["dollars"]["yearly_tax_drag"] == pytest.approx(1000 * 0.04 * C.ORDINARY_TAX)
    assert ira["dollars"]["yearly_tax_drag"] == 0 and ira["points"]["cost"] > taxable["points"]["cost"]
    # dollars follow the amount, and the holding says how many years of the client's need it covers
    big = score_asset(holding(asset_type="ETF", value=200000, expense_ratio=0.005), "EQUITY", 0.055, share=0.5,
                      annual_need=50000)
    small = score_asset(holding(asset_type="ETF", value=20000, expense_ratio=0.005), "EQUITY", 0.055, share=0.05)
    assert big["dollars"]["yearly_cost"] == pytest.approx(1000) == pytest.approx(small["dollars"]["yearly_cost"] * 10)
    assert big["measures"]["years_of_need_covered"] == pytest.approx(4.0)
    assert big["points_contributed"] == pytest.approx(0.5 * big["score"])


def test_proposal_marks_new_purchases_and_keeps_the_original_gain():
    from scoring.portfolio import resolve
    plan = [{"id": "k", "keep": "h1", "value": 10000},
            {"id": "n", "asset_type": "ETF", "account": "TAXABLE", "value": 5000, "funded_from": "TAXABLE"}]
    out = {s["id"]: s for s in resolve(SAMPLE["current_portfolio"], plan)}
    assert out["n"]["_new"] and "_new" not in out["k"]
    assert out["k"]["value"] == 10000 and out["k"]["_orig_value"] == 50000
    assert gain_of(out["k"]) == pytest.approx(0.8)    # h1: value 50,000, basis 10,000, only a part is kept


def gain_of(spec):
    from scoring.asset_score import gain_share
    return gain_share(spec)


def test_failing_late_scores_better_than_failing_early():
    assert _lasting_credit(None, 65, 90) == 1
    assert _lasting_credit(82, 65, 90) > _lasting_credit(75, 65, 90) > _lasting_credit(66, 65, 90) > 0
    assert _lasting_credit(65, 65, 90) == 0


def _options():
    keep_all = [{"id": f"k{i}", "keep": f"h{i}"} for i in range(1, 8)]
    return {"Same as now": keep_all}


def test_unchanged_option_scores_like_the_current_portfolio():
    out = score_portfolios(SAMPLE["client"], SAMPLE["current_portfolio"], _options(), SAMPLE["scenarios"][1],
                           n_draws=10, seed=3)
    now, same = out["current"], out["options"]["Same as now"]
    assert same["score"] == pytest.approx(now["score"]) and same["points_above_current"] == pytest.approx(0)
    assert all(abs(v) < 1e-6 for k, v in same["why"].items() if not k.startswith("bad_run"))
    assert sum(r["weight"] for r in now["assets"]) == pytest.approx(1)
    assert 0 <= now["score"] <= 100 and now["score_range"][0] <= now["score_range"][1]


def test_same_draws_and_seed_give_the_same_answer_and_why_adds_up():
    options = {"Cash": [{"id": "c", "asset_type": "MONEY_MARKET", "account": "TAXABLE", "value": 100000,
                         "income_yield": 0.03, "funded_from": "TAXABLE"}] + [{"id": f"k{i}", "keep": f"h{i}"}
                                                                           for i in (2, 3, 4, 5, 6, 7)]}
    args = (SAMPLE["client"], SAMPLE["current_portfolio"], options, SAMPLE["scenarios"][1])
    a, b = score_portfolios(*args, n_draws=10, seed=5), score_portfolios(*args, n_draws=10, seed=5)
    assert a["options"]["Cash"]["score"] == b["options"]["Cash"]["score"]
    why = a["options"]["Cash"]["why"]
    assert (why["market_difference_before_any_cost"] + why["fees_switch_cost_and_tax_paid_along_the_way"]
            + why["tax_owed_if_cashed_out"]) == pytest.approx(why["total"])
    assert why["memo_switch_cost_paid_on_day_one"] >= 0


def test_capped_score_is_flagged_and_still_ranks_by_the_uncapped_score():
    out = score_portfolios(SAMPLE["client"], SAMPLE["current_portfolio"], _options(), SAMPLE["scenarios"][1],
                           n_draws=10, seed=3)
    now = out["current"]
    assert now["capped"] == (now["prob_money_lasts"] < C.FAIL_CAP_BELOW)
    assert now["score"] == min(now["uncapped_score"], C.FAIL_CAP) if now["capped"] else now["score"] == now["uncapped_score"]


def test_endpoint_checks_and_route_registered():
    body = {"client": SAMPLE["client"], "current_portfolio": SAMPLE["current_portfolio"],
            "proposed_options": [{"name": "A", "holdings": _options()["Same as now"]}], "scenario": SAMPLE["scenarios"][1]}
    out = score({**body, "n_draws": 5})
    assert out["ranking"] and set(out["options"]) == {"A"}
    with pytest.raises(ValueError, match="n_draws"):
        score({**body, "n_draws": 2})
    with pytest.raises(ValueError, match="scenario is required"):
        score({k: v for k, v in body.items() if k != "scenario"})
    from server.app import ROUTES
    assert ROUTES["/api/score"] is score and "/api/score_intake" in ROUTES


def test_score_intake_returns_every_field_the_results_card_reads():
    from scoring.api import score_intake
    form = json.loads((ROOT / "data" / "sample_inputs" / "p102_mid_career.json").read_text())
    out = score_intake({**form, "compare": {"n_draws": 10}})
    assert out["ranking"][-1] != "" and set(out["options"]) <= set(out["ranking"])
    for entry in (out["current"], *out["options"].values()):
        for key in ("score", "uncapped_score", "capped", "asset_part", "simulation_part", "score_range", "prob_money_lasts",
                    "average_failure_age", "p10_after_tax_wealth", "assets"):
            assert key in entry
        for asset in entry["assets"]:
            assert {"name", "account", "value", "weight", "score", "points", "dollars", "measures", "measured"} <= set(asset)
            assert {"return", "risk", "cost", "access", "transition", "concentration"} <= set(asset["points"])
            assert {"transition_cost"} <= set(asset["measures"]) and "cost_to_leave_or_enter" in asset["dollars"]
    for option in out["options"].values():
        for key in ("points_above_current", "batches_better_than_current", "batches", "why"):
            assert key in option
        for key in ("market_difference_before_any_cost", "fees_switch_cost_and_tax_paid_along_the_way", "tax_owed_if_cashed_out",
                    "total", "bad_run_total_10th_percentile", "memo_switch_cost_paid_on_day_one", "memo_extra_yearly_fees_paid",
                    "memo_extra_tax_paid"):
            assert key in option["why"]
    assert out["draws"] == 10
