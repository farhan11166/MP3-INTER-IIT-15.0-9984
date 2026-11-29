import csv
from datetime import date

import pytest

from backtest.contracts import AssetRequest
from backtest.providers.benchmarks.commodity import DATA_FILE
from backtest.registry import DATA_DIR, Registry
from server.service import analyze, project, project_portfolios


def commodity_portfolio():
    return {
        "client": {"persona_id": "Commodity example", "current_age": 50, "retirement_age": 65},
        "current_holdings": [
            {"holding_id": "metal", "asset_class": "COMMODITY", "commodity": "GOLD", "current_market_value": 10_000},
            {"holding_id": "cash", "asset_class": "MONEY_MARKET", "current_market_value": 5_000},
        ],
        "proposed_options": [{"option_id": "pi1", "holdings": [
            {"replaces": "metal", "asset_class": "COMMODITY", "commodity": "SILVER", "proposed_value": 10_000},
        ]}],
        "options": {"start": "2015-12-31", "end": "2025-12-31"},
    }


def test_commodity_holding_uses_selected_prices_and_shared_months():
    result = analyze(commodity_portfolio())
    assert result["status"] == "ok"
    shared = result["series"][0]
    assert shared["return_basis"] == "mixed_price_and_total_return"
    assert shared["frequency"] == "monthly"
    assert result["decisions"][0]["reason"] == "commodity_benchmark_history"
    with (DATA_DIR / DATA_FILE).open(encoding="utf-8", newline="") as source:
        prices = {(row["Commodity"], row["Date"]): float(row["Price"]) for row in csv.DictReader(source)}
    assets = [row for row in result["asset_backtests"] if row["asset_class"] == "COMMODITY"]
    assert [row["asset"]["identifier"] for row in assets] == ["GOLD", "SILVER"]
    for code, row in zip(("GOLD", "SILVER"), assets, strict=True):
        assert row["return_basis"] == "price_return"
        for window in [row, *row["windows"].values()]:
            assert window["ending_value"] == pytest.approx(10_000 * prices[code, window["end"]] / prices[code, window["start"]])
    assert set(shared["windows"]) == {"1yr", "3yr", "5yr", "10yr"}


def test_commodity_reports_unknown_codes_and_preserves_other_asset_history():
    payload = commodity_portfolio()
    payload["current_holdings"][0]["commodity"] = "UNKNOWN"
    result = analyze(payload)
    assert result["status"] == "incomplete"
    assert result["holdings"][0]["code"] == "unknown_commodity"
    assert any(row["asset_class"] == "MONEY_MARKET" and row["status"] == "ok" for row in result["asset_backtests"])


def test_default_commodity_asset_range_does_not_fabricate_earlier_months():
    payload = commodity_portfolio()
    payload.pop("options")
    payload["current_holdings"][0]["commodity"] = "WTI"
    result = analyze(payload)
    commodity = result["asset_backtests"][0]
    market = Registry()
    first_month = min(market.monthly_return_dates(AssetRequest("COMMODITY", "WTI"), date.today()))
    assert commodity["start"] < first_month.isoformat()
    assert commodity["start"] == "1982-01-31"


def test_each_commodity_projects_from_its_own_price_growth():
    provider = Registry().provider("COMMODITY")
    for code, prices in provider.levels.items():
        result = project({"asset_type": "COMMODITY", "commodity": code, "amount": 10_000,
                          "years": 5, "n_paths": 101, "inflation": 0.025})
        sample = result["sample"]
        first_return = date.fromisoformat(sample["start"] + "-01")
        start = max(day for day in prices if day < first_return)
        end = date.fromisoformat(result["start_date"])
        expected = 10_000 * (prices[end] / prices[start]) ** (60 / sample["months"])
        simulation = result["series"]["bootstrap_base"]
        assert simulation["nominal"]["p50"][-1] == round(expected, 2), code
        assert simulation["real"]["p50"][-1] == round(expected / 1.025 ** 5, 2), code
        assert "replay_history" in result["series"], code


def test_commodity_portfolio_distinguishes_benchmarks_on_shared_paths():
    gold = {"asset_type": "COMMODITY", "commodity": "GOLD", "amount": 10_000}
    silver = {**gold, "commodity": "SILVER"}
    equity = {"asset_type": "SP500_INDEX", "amount": 5000}
    result = project_portfolios({"portfolios": [
        {"name": "Current", "holdings": [gold, equity]},
        {"name": "Repeat", "holdings": [gold, equity]},
        {"name": "Swap", "holdings": [silver, equity]},
    ], "years": 10, "n_paths": 101})
    current, repeat, swap = result["portfolios"]
    assert set(result["sample"]["own_range"]) == {"SP500", "COMMODITY:GOLD", "COMMODITY:SILVER"}
    assert current["series"] == repeat["series"]
    assert current["series"]["nominal"]["p50"] != swap["series"]["nominal"]["p50"]
    assert current["holdings"][0]["commodity"] == "GOLD"
    assert swap["holdings"][0]["commodity"] == "SILVER"
    assert current["holdings"][1]["basis"] == swap["holdings"][1]["basis"]


def test_unknown_commodity_does_not_get_a_proxy_projection():
    with pytest.raises(ValueError, match="supported commodity benchmark"):
        project({"asset_type": "COMMODITY", "commodity": "UNKNOWN", "amount": 10_000, "years": 5})
