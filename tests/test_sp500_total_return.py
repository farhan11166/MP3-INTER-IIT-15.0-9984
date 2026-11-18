import csv
import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from backtest.contracts import AssetRequest, HistoryUnavailable
from backtest.registry import BACKTEST_DIR, Registry
from server import service

ROOT = Path(__file__).resolve().parent.parent
SP = {"asset_class": "SP500_INDEX", "ticker": "SP500"}
TBILL = {"asset_class": "TREASURY"}


def _intake(current, proposed):
    data = json.load(open(ROOT / "data" / "sample_inputs" / "p102_mid_career.json"))
    data["current_holdings"] = [dict(holding_id=f"h{i + 1}", current_market_value=50000, **h) for i, h in enumerate(current)]
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "Proposal", "holdings": [
        dict(replaces=f"h{i + 1}", proposed_value=50000, **h) for i, h in enumerate(proposed)]}]
    return data


def test_each_month_is_the_price_return_plus_the_previous_months_dividend_yield_over_twelve():
    registry = Registry()
    tr = registry.history(AssetRequest("SP500_TR", "SP500"), date(2007, 12, 31), date(2009, 12, 31))
    px = registry.history(AssetRequest("SP500_INDEX", "SP500"), date(2007, 12, 31), date(2009, 12, 31), "monthly")
    assert tr.frequency == "monthly" and tr.return_basis == "total_return" and len(tr.points) == 25
    assert [d for d, _ in tr.points] == [d for d, _ in px.points]
    yields = {r["date"][:7]: float(r["dividend_yield"]) / 100 for r in csv.DictReader(open(ROOT / "data" / "sp500-dividend-yield.csv"))}
    for i in (1, 10, 24):  # Jan 2008, Oct 2008 (the crash), Dec 2009
        (d0, p0), (_, p1) = px.points[i - 1], px.points[i]
        expected = p1 / p0 - 1 + yields[f"{d0.year}-{d0.month:02d}"] / 12
        assert tr.points[i][1] / tr.points[i - 1][1] - 1 == pytest.approx(expected, rel=1e-12)
    assert tr.points[10][0] == date(2008, 10, 31) and tr.points[10][1] / tr.points[9][1] - 1 == pytest.approx(-0.1694 + 0.0211 / 12, abs=0.002)


def test_it_has_the_price_indexs_own_shape_and_runs_about_two_percent_a_year_higher():
    registry = Registry()
    window = (date(1991, 12, 31), date(2025, 12, 31))
    tr = np.array([v for _, v in registry.history(AssetRequest("SP500_TR", "SP500"), *window).points])
    px = np.array([v for _, v in registry.history(AssetRequest("SP500_INDEX", "SP500"), *window, "monthly").points])
    total, price = np.diff(np.log(tr)), np.diff(np.log(px))
    assert np.corrcoef(total, price)[0, 1] > 0.999 and total.std() == pytest.approx(price.std(), rel=0.02)
    assert 0.015 < (total.mean() - price.mean()) * 12 < 0.025  # the dividends: about 2% a year


def test_provider_refuses_what_it_cannot_serve():
    registry = Registry()
    for request, window, frequency, code in [
        (AssetRequest("SP500_TR", "VTI"), (date(2010, 12, 31), date(2012, 12, 31)), "monthly", "unknown_index"),
        (AssetRequest("SP500_TR", "SP500"), (date(2010, 12, 31), date(2012, 12, 31)), "daily", "unsupported_frequency"),
        (AssetRequest("SP500_TR", "SP500"), (date(1900, 12, 31), date(1905, 12, 31)), "monthly", "partial_coverage"),
        (AssetRequest("SP500_TR", "SP500"), (date(2030, 12, 31), date(2032, 12, 31)), "monthly", "partial_coverage"),
    ]:
        with pytest.raises(HistoryUnavailable) as error:
            registry.history(request, *window, frequency)
        assert error.value.code == code


def test_an_s_and_p_only_portfolio_is_unchanged_and_still_gets_retirement_values():
    out = service.analyze(_intake([SP, SP], [SP, SP]))
    assert out["status"] == "ok" and out["series"][0]["return_basis"] == "price_return"
    assert out["results"][0]["survival_prob_age_90"] is not None
    assert not any("total return" in n for n in out["notes"])


def test_an_s_and_p_holding_beside_a_bond_like_holding_runs_on_the_total_return_proxy():
    out = service.analyze(_intake([SP, TBILL], [SP, {"asset_class": "MONEY_MARKET"}]))
    assert out["status"] == "ok" and out["series"][0]["return_basis"] == "total_return"
    sources = {row["current_price_source"] for row in out["decisions"]}
    assert any(s.startswith("S&P 500 total return") for s in sources) and any("DGS1" in s for s in sources)
    assert any("shown as total return" in n for n in out["notes"])  # the advisor is told
    assert out["results"][0]["survival_prob_age_90"] is not None  # retirement values for any mix


def test_without_the_proxy_provider_the_mixed_portfolio_is_still_refused(tmp_path):
    spec = json.loads((BACKTEST_DIR / "providers.json").read_text())
    spec["SP500_TR"]["enabled"] = False
    config = tmp_path / "providers.json"
    config.write_text(json.dumps(spec))
    out = service.analyze(_intake([SP, TBILL], [SP, TBILL]), market=Registry(config))
    assert out["status"] == "incomplete" and {h["code"] for h in out["holdings"]} == {"different_return_basis"}
