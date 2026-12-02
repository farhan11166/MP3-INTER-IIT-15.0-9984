"""Crypto holdings: the backtest provider (data/crypto/<SYMBOL>.csv at month ends), the projection on the coin's own
months, and the coin falling back to Bitcoin's history when it is too new. Synthetic coin files in a temp folder, so
the tests do not need the downloaded prices (data/crypto is git-ignored)."""
import csv
import shutil
from datetime import date, timedelta

import numpy as np
import pytest

from backtest.contracts import AssetRequest, HistoryUnavailable
from backtest.engine import STOCK_CLASSES, Holding, backtest_holding
from backtest.registry import DATA_DIR, Registry
from core.asset_projection import CRYPTO_SCENARIOS, crypto_key, project_portfolios
from core.crypto_projection import PROXY, coin_history, project_crypto
from core.history import MIN_MONTHS


def write_coin(folder, symbol, start, end, growth=0.02, skip=()):
    """Daily closes growing `growth` a month (smoothly), leaving out the days in `skip`."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{symbol}.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Date", "Close"])
        day, price = start, 100.0
        while day <= end:
            if day not in skip:
                writer.writerow([day.isoformat(), repr(price)])
            day += timedelta(days=1)
            price *= (1 + growth) ** (1 / 30.4375) * (1.03 if day.day == 15 and day.month % 2 else 0.97 if day.day == 15 else 1)


@pytest.fixture
def market(tmp_path):
    """A data folder with the real CPI and S&P files plus synthetic coins."""
    for name in ("S&P_500_Historical_Data.csv", "Inflation rate.csv"):
        shutil.copy(DATA_DIR / name, tmp_path / name)
    write_coin(tmp_path / "crypto", "BTC", date(2012, 1, 10), date(2026, 3, 14))
    write_coin(tmp_path / "crypto", "NEW", date(2025, 6, 1), date(2026, 3, 14))
    write_coin(tmp_path / "crypto", "GAP", date(2018, 1, 1), date(2026, 3, 14),
               skip={date(2020, 5, d) for d in range(20, 32)})
    return Registry(data_dir=tmp_path)


def test_month_ends_only_count_complete_months(market):
    provider = market.provider("CRYPTO")
    levels = provider.levels(AssetRequest("CRYPTO", "btc"))
    assert min(levels) == date(2012, 1, 31)  # a partial first month still has a month-end close
    assert max(levels) == date(2026, 2, 28)  # March is not over yet
    gap = provider.levels(AssetRequest("CRYPTO", "GAP"))
    assert date(2020, 5, 31) not in gap and date(2020, 4, 30) in gap  # no close near the end of May 2020


def test_missing_or_invalid_coins_say_what_to_do(market):
    with pytest.raises(HistoryUnavailable, match="investing_data.crypto --symbols DOGE"):
        market.provider("CRYPTO").levels(AssetRequest("CRYPTO", "DOGE"))
    with pytest.raises(HistoryUnavailable, match="coin symbol"):
        market.provider("CRYPTO").levels(AssetRequest("CRYPTO", ""))
    with pytest.raises(HistoryUnavailable, match="not a coin symbol"):
        market.provider("CRYPTO").levels(AssetRequest("CRYPTO", "../BTC"))


def test_single_coin_backtest_uses_its_whole_history_as_total_return(market):
    result = backtest_holding(Holding("CRYPTO", 10_000, ticker="BTC"), market, date(1, 1, 1), date(2026, 3, 14))
    assert (result["start"], result["end"]) == (date(2012, 1, 31), date(2026, 2, 28))
    assert result["return_basis"] == "total_return" and result["frequency"] == "monthly"
    assert set(result["windows"]) == {"1yr", "3yr", "5yr", "10yr"}
    assert "CRYPTO" in STOCK_CLASSES  # a coin sale is taxed like a stock's (short or long term)


def test_projection_follows_the_crypto_scenario_rate_not_the_coins_history(market):
    result, note = project_crypto(market, "BTC", 10_000, 10, n_paths=400)
    assert note == ""
    assert {"bootstrap_low", "bootstrap_base", "bootstrap_historical", "replay_history"} <= set(result.results)
    base = result.results["bootstrap_base"]
    assert base.basis.startswith("BTC daily closes")
    median = float(np.median(base.paths[:, -1]))
    assert median == pytest.approx(10_000 * (1 + CRYPTO_SCENARIOS["base"]) ** 10, rel=0.1)


def test_a_coin_too_new_is_projected_on_bitcoin_and_says_so(market):
    used, months, _, note = coin_history(market, "NEW")
    assert used == PROXY and months[0] == "2012-02" and "proxy" in note
    result, note = project_crypto(market, "NEW", 10_000, 5, n_paths=200)
    assert result.basis.startswith("BTC") and "NEW" in note


def test_portfolio_projection_keeps_each_coin_on_its_own_months(market):
    sp = market.data_dir / "S&P_500_Historical_Data.csv"
    from core.asset_projection import load_sp500_last_date, load_sp500_monthly
    months, returns = load_sp500_monthly(sp)
    _, coin_months, coin_returns, _ = coin_history(market, "GAP")
    run = project_portfolios({"CI": [{"asset_type": "SP500_INDEX", "amount": 5_000},
                                     {"asset_type": "CRYPTO", "ticker": "GAP", "amount": 5_000}]}, 5, n_paths=200,
                             log_returns=returns, months=months, last_date=load_sp500_last_date(sp),
                             crypto_histories={crypto_key("GAP"): (coin_months, coin_returns)})
    _, parts = run.results["CI"]
    assert parts[1].basis.startswith("GAP daily closes")
    assert run.sample["start"] == coin_months[0]  # the latest unbroken run, after the May 2020 gap


def test_a_coin_that_barely_overlaps_the_sp500_file_falls_back_to_bitcoin(market):
    _, months, _, _ = coin_history(market, "GAP")
    used, _, _, note = coin_history(market, "GAP", until=months[MIN_MONTHS - 2])  # one month short of the minimum
    assert used == PROXY and "shared with the S&P 500" in note


def test_switch_replay_grows_a_coin_on_its_own_prices_from_its_first_year_end(market, monkeypatch):
    from backtest import switch
    monkeypatch.setattr(switch, "_registry", lambda: market)
    rates = switch.AllRates(None, {"h1": "gap"}, {"name": "Base", "rates": {}})
    first, coin = rates.first_month([{"id": "h1", "asset_type": "CRYPTO"}, {"id": "h2", "asset_type": "ETF"}])
    assert (first, coin) == (date(2018, 1, 31), "GAP")
    spec = {"id": "h1", "expense_ratio": 0.0, "advisory_fee": 0.0}
    position = type("P", (), {"spec": spec, "kind": "CRYPTO"})()
    assert rates.source(position) == "GAP month-end closes"
    factors = rates.factors(position, date(2021, 12, 31), date(2023, 12, 31), "annual")
    assert sorted(factors) == [date(2022, 12, 31), date(2023, 12, 31)]
    assert factors[date(2022, 12, 31)] == pytest.approx(1.02 ** 12, rel=0.05)
