"""Crypto prices saved for offline use: the downloader, the offline reader and the scoring hook (no network)."""
import csv
import math
from datetime import date, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from investing_data import crypto, local
from scoring import asset_stats


def hit(symbol, exchange, pair_id, kind="crypto"):
    return {"pair_id": pair_id, "symbol": symbol, "name": symbol, "exchange": exchange, "country": "", "kind": kind, "us": False}


def test_the_usd_pair_on_the_longest_history_exchange_is_chosen():
    hits = [hit("BTC/EUR", "Kraken", 1), hit("BTC/USD", "Binance", 2), hit("BTC/USD", "Bitfinex", 3),
            hit("BTCB/USD", "Gate.io", 4), hit("BTC/USD", "SomeNewExchange", 5)]
    assert crypto.choose("BTC", hits)["pair_id"] == 3                  # Bitfinex beats Binance and unknown exchanges
    assert crypto.choose("BTC", [hit("BTC/USD", "Mystery", 9)])["pair_id"] == 9
    assert crypto.choose("BTC", [hit("BTCB/USD", "Binance", 4), hit("BTC/EUR", "Kraken", 1)]) is None
    assert crypto.choose("BTC", [hit("BTC/USD", "Binance", 2, kind="equities")]) is None


def test_fetch_saves_daily_closes_and_reports_missing_and_failed_coins(tmp_path, monkeypatch):
    days = pd.date_range("2024-01-01", periods=5, freq="D")
    closes = pd.Series([100.0, 101.5, 99.0, 102.0, 103.25], index=days)
    seen = {}

    def history(pair_id, years, chunk_years):
        seen.update(pair_id=pair_id, years=years, chunk=chunk_years)
        if pair_id == 7:
            raise RuntimeError("investing.com request failed (HTTP 403)")
        return closes

    def search(query, kinds):
        assert kinds == ("crypto",) and query.endswith("/USD")
        return {"BTC/USD": [hit("BTC/USD", "Bitfinex", 3)], "BAD/USD": [hit("BAD/USD", "Kraken", 7)]}.get(query, [])

    monkeypatch.setattr(crypto, "client", SimpleNamespace(search=search, history=history))
    monkeypatch.setattr(crypto, "OUT", tmp_path)
    ok = crypto.fetch("BTC", 20)
    assert ok["status"] == "ok" and ok["rows"] == 5 and ok["exchange"] == "Bitfinex" and ok["name"] == "Bitcoin"
    assert seen == {"pair_id": 3, "years": 20, "chunk": 13}            # 13-year chunks: 365 rows a year stays under 5,000
    rows = list(csv.DictReader((tmp_path / "BTC.csv").open()))
    assert rows[0] == {"Date": "2024-01-01", "Close": "100.0"} and len(rows) == 5
    assert crypto.fetch("NOPE", 20)["status"] == "not_found" and not (tmp_path / "NOPE.csv").exists()
    err = crypto.fetch("BAD", 20)
    assert err["status"] == "error" and "403" in err["note"] and not (tmp_path / "BAD.csv").exists()


def test_the_builtin_list_has_unique_plain_symbols_and_no_stablecoins():
    assert "BTC" in crypto.COINS and "ETH" in crypto.COINS and len(crypto.COINS) >= 50
    assert all(s == s.upper() and s.replace("1", "").isalnum() for s in crypto.COINS)
    assert not {"USDT", "USDC", "DAI", "BUSD", "TUSD"} & set(crypto.COINS)


def test_offline_reader_uses_the_saved_file_and_never_goes_online_when_told_not_to(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "CRYPTO", tmp_path)
    (tmp_path / "BTC.csv").write_text("Date,Close\n2024-01-01,100.0\n2024-01-02,110.0\n")
    s = local.closes("btc", kind="crypto", online=False)
    assert list(s) == [100.0, 110.0] and local.saved("BTC", "crypto") and not local.saved("ETH", "crypto")
    with pytest.raises(local.StockUnavailable, match="online lookup is off"):
        local.closes("ETH", kind="crypto", online=False)
    with pytest.raises(ValueError, match="kind"):
        local.closes("BTC", kind="bond")
    assert not local.saved("BTC")                                      # the stock folder is separate


def test_scoring_measures_a_coin_from_its_own_history(tmp_path, monkeypatch):
    monkeypatch.setattr(asset_stats, "DATA", tmp_path)
    (tmp_path / "crypto").mkdir()
    day, lines = date(2016, 1, 1), ["Date,Close"]
    for i in range(365 * 11):                                           # 11 years of daily prices, +/- 20% swings
        lines.append(f"{day + timedelta(days=i)},{100 * 1.001 ** i * (1.2 if (i // 30) % 2 else 0.8)}")
    (tmp_path / "crypto" / "BTC.csv").write_text("\n".join(lines))
    own = asset_stats.asset_risk("BTC", "CRYPTO", 0.04)
    assert own["source"].startswith("own history, 120 months") and "data/crypto/BTC.csv" in own["source"]
    assert own["volatility"] > 0.5 and own["drawdown"] > 0.1 and not math.isnan(own["price_return"])
    assumed = asset_stats.asset_risk("ETH", "CRYPTO", 0.04)             # no file: the class average
    assert assumed["source"].startswith("assumed") and assumed["volatility"] == asset_stats.CLASS_RISK["CRYPTO"][0]
    assert asset_stats.asset_risk("BTC", "GOLD", 0.04)["source"].startswith("assumed")   # only crypto reads data/crypto
