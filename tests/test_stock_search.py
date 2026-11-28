"""The ticker dropdown's backend: stocks saved in data/stocks, ranked by how well they match what was typed."""
import pytest

from server import stock_search
from server.app import ROUTES

INDEX = """ticker,status,pair_id,name,exchange,rows,first,last,note
AAPL,ok,1,Apple Inc,NASDAQ,100,2000-01-03,2026-11-27,
AAP,ok,2,Advance Auto Parts Inc,NYSE,100,2000-01-03,2026-11-27,
APLE,ok,3,Apple Hospitality REIT,NYSE,100,2000-01-03,2026-11-27,
KO,ok,4,Coca-Cola   Co,NYSE,100,2000-01-03,2026-11-27,
BRK-B,ok,5,Berkshire Hathaway Class B,NYSE,100,2000-01-03,2026-11-27,
GONE,ok,6,Deleted File Corp,NYSE,100,2000-01-03,2026-11-27,
ZZZ,not_found,,,,,,,no US listing with this symbol
BAD,error,,,,,,,boom
MSFT,ok,7,Microsoft Corporation,NASDAQ,100,2000-01-03,2026-11-27,
"""


@pytest.fixture
def saved(tmp_path, monkeypatch):
    (tmp_path / "_index.csv").write_text(INDEX, encoding="utf-8")
    for t in ("AAPL", "AAP", "APLE", "KO", "BRK-B", "MSFT"):      # GONE has no price file
        (tmp_path / f"{t}.csv").write_text("Date,Close\n2026-11-27,1\n")
    monkeypatch.setattr(stock_search, "STOCKS", tmp_path)
    stock_search._cache.update(key=None, rows=[])
    return tmp_path


def tickers(q, **kw):
    return [r["ticker"] for r in stock_search.search({"q": q, **kw})["results"]]


def test_ticker_matches_come_first_then_company_names(saved):
    assert tickers("aap") == ["AAP", "AAPL"]                 # ticker prefixes, shorter ticker first
    assert tickers("apple") == ["AAPL", "APLE"]              # company-name words, no ticker matches
    assert tickers("AAPL") == ["AAPL"]
    assert tickers("coca") == ["KO"] and tickers("hathaway") == ["BRK-B"]
    assert tickers("micro") == ["MSFT"] and tickers("cola") == ["KO"]   # later in the name still matches
    assert tickers("zzzz") == []


def test_only_saved_ok_stocks_are_offered_and_names_are_tidied(saved):
    assert "GONE" not in tickers("gone") and "ZZZ" not in tickers("zzz") and "BAD" not in tickers("bad")
    out = stock_search.search({"q": "ko"})
    assert out["results"][0] == {"ticker": "KO", "name": "Coca-Cola Co", "exchange": "NYSE",
                                 "first": "2000-01-03", "last": "2026-11-27"}
    assert out["total"] == 6 and out["matches"] == 1


def test_limit_and_the_count_of_further_matches(saved):
    out = stock_search.search({"q": "a", "limit": 2})
    assert len(out["results"]) == 2 and out["matches"] > 2


def test_empty_query_and_a_missing_folder_answer_with_nothing(saved, monkeypatch, tmp_path):
    assert stock_search.search({"q": "  "}) == {"results": [], "total": 6, "matches": 0}
    monkeypatch.setattr(stock_search, "STOCKS", tmp_path / "nowhere")
    assert stock_search.search({"q": "aap"}) == {"results": [], "total": 0, "matches": 0}


def test_the_list_follows_the_index_file_when_it_changes(saved):
    assert tickers("tsla") == []
    (saved / "TSLA.csv").write_text("Date,Close\n2026-11-27,1\n")
    (saved / "_index.csv").write_text(INDEX + "TSLA,ok,9,Tesla Inc,NASDAQ,100,2010-06-29,2026-11-27,\n")
    assert tickers("tsla") == ["TSLA"]


def test_bad_requests_are_refused_and_the_route_exists(saved):
    for bad in ({"q": 5}, {"q": "a", "limit": 0}, {"q": "a", "limit": 21}, {"q": "a", "limit": True}, {"q": "a", "limit": "3"}):
        with pytest.raises(ValueError):
            stock_search.search(bad)
    with pytest.raises(ValueError):
        stock_search.search([])
    assert ROUTES["/api/stock_search"] is stock_search.search
    assert tickers("x" * 500) == []                           # an over-long query is cut, not an error


CRYPTO_INDEX = """ticker,status,pair_id,name,exchange,rows,first,last,note
BTC,ok,1,Bitcoin,Bitfinex,5000,2012-02-02,2026-11-28,
ETH,ok,2,Ethereum,Bitfinex,3900,2016-03-10,2026-11-28,
ETC,ok,3,Ethereum Classic,Kraken,3000,2016-07-24,2026-11-28,
FAKE,not_found,,,,,,,no FAKE/USD pair on investing.com
"""


def test_crypto_is_searched_in_its_own_folder_by_symbol_and_name(saved, monkeypatch, tmp_path):
    coins = tmp_path / "coins"
    coins.mkdir()
    (coins / "_index.csv").write_text(CRYPTO_INDEX, encoding="utf-8")
    for t in ("BTC", "ETH", "ETC"):
        (coins / f"{t}.csv").write_text("Date,Close\n2026-11-28,1\n")
    monkeypatch.setattr(stock_search, "CRYPTO", coins)
    assert tickers("bit", kind="crypto") == ["BTC"]
    assert tickers("eth", kind="crypto") == ["ETH", "ETC"]       # the symbol first, then the name "Ethereum Classic"
    assert tickers("classic", kind="crypto") == ["ETC"] and tickers("fake", kind="crypto") == []
    assert stock_search.search({"q": "btc", "kind": "crypto"})["total"] == 3
    assert tickers("btc") == []                                   # stocks and coins are kept apart
    assert tickers("aap") == ["AAP", "AAPL"]                      # the stock list is unchanged
    with pytest.raises(ValueError, match="kind"):
        stock_search.search({"q": "a", "kind": "bond"})
