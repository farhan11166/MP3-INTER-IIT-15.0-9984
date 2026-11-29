# investing_data

## Monthly commodity benchmarks

Run `python -m investing_data.download_commodities` to save the World Bank Pink Sheet's monthly commodity prices to
`data/commodities/monthly_prices.csv`. To import a workbook you already have, pass `--workbook <path-to-xlsx>`.
Each row contains the observation month (labelled with its last calendar day), commodity code, price and source
unit. The observations are monthly averages. Missing values are omitted. Use the dates to check for gaps before
calculating monthly returns. These benchmarks measure commodity prices. Fund returns and futures strategy
returns require their own histories.

In the dashboard, choose **Commodity benchmark** under Current investments or Proposed investments, then use the
**Commodity** dropdown. The individual backtest shows 1Y, 3Y, 5Y, 10Y and Max where available. The portfolio chart
uses shared coverage within the run dates. Commodity benchmarks are historical only.

Stock and crypto price data from investing.com, held in RAM (nothing is written to disk).
This is a standalone copy of the fetcher from the Stocktry project; it does not import from that repo.

Needs `curl_cffi` (impersonates a browser so investing.com's Cloudflare lets requests through) and `pandas`.

| File | What it does |
|---|---|
| `client.py` | `search(query, kinds=("equities", "crypto"))` returns matching pairs; `history(pair_id)` returns daily closes as a `pd.Series` (up to 51 years, fetched in 13-year chunks so crypto's 7-day weeks stay under the endpoint's 5000-row cap) |
| `returns.py` | `returns(closes)` gives buy-and-hold total return % for 1W ... 50Y |
| `store.py` | In-RAM store: `add`, `remove`, `refresh`, `retry`, `wait`, `get`, `closes`, `results`. Downloads run on 3 background threads |

```python
from investing_data import search, history, store

btc = search("bitcoin")[0]          # {'pair_id': 945629, 'symbol': 'BTC/USD', 'kind': 'crypto', ...}
aapl = search("apple")[0]           # {'pair_id': 6408, 'symbol': 'AAPL', 'kind': 'equities', 'us': True, ...}

s = history(aapl["pair_id"])        # one-off fetch, returns a pd.Series

store.add(btc); store.add(aapl)     # background downloads into RAM
store.wait()
store.closes(btc["pair_id"])        # pd.Series
store.results()                     # rows with 1W..50Y returns + progress counts
```

`search` filters on investing.com's `pair_type`. Pass e.g. `kinds=("equities", "crypto", "etf")` for other kinds.

## Download every stock once, for offline use

`download.py` saves each stock in `data/equity/cik_ticker_sic.csv` (10,403 tickers) as `data/stocks/<TICKER>.csv`
(`Date,Close`, price only, not dividend adjusted). After that nothing needs investing.com.

Set up on a new computer (Python 3.10+):

```
git clone <repo> && cd <repo>
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
.venv/bin/python -m investing_data.download --limit 20     # try 20 first
.venv/bin/python -m investing_data.download --years 35     # then everything (35 is the default)
```

- Options: `--tickers AAPL MSFT`, `--limit N`, `--years N` (default 35), `--workers N` (default 10), `--retry-missing`.
- It can be stopped and restarted. Saved tickers are skipped and failures are retried. `data/stocks/_index.csv`
  lists every ticker with ok / not_found / error, the investing.com name, row count and date range.
- Speed: investing.com takes 6 to 10 seconds to answer one stock, so speed comes from fetching many at once. With
  10 to 12 workers it measured about 0.9 seconds per stock, so the full list is roughly 2.5 hours. More workers may get
  you rate limited (403). If that happens, lower `--workers` and run it again.

### Offline first, online only when missing

```python
from investing_data.local import closes
closes("AAPL")                 # reads data/stocks/AAPL.csv
closes("AAPL", online=False)   # never goes online
```

`closes()` reads the saved file. Only if the file is missing does it try investing.com once and save the result for
next time. With no internet, or without `curl_cffi` installed, it raises `StockUnavailable` with the reason. Reading
saved files needs neither internet nor `curl_cffi`.
- The files are not read by the backtest yet. Listed stocks still map to the Fama-French industry portfolios.

## Crypto, saved the same way

`crypto.py` saves daily US-dollar closes for about 60 large coins (BTC, ETH, SOL, XRP, ADA, DOGE and so on, no stablecoins)
as `data/crypto/<SYMBOL>.csv` (`Date,Close`) plus `data/crypto/_index.csv`.

```
.venv/bin/python -m investing_data.crypto --limit 5            # try 5 first
.venv/bin/python -m investing_data.crypto                      # the whole built-in list
.venv/bin/python -m investing_data.crypto --symbols BTC LINK   # or specific coins
```

- It looks up the `SYMBOL/USD` pair on investing.com and prefers the exchange most likely to have the longest
  history (Bitstamp, Bitfinex, Kraken, Coinbase Pro, then Binance). The exchange used is in `_index.csv`. History
  length differs by coin: BTC starts in 2012 on Bitfinex, XRP in 2019 on Coinbase Pro.
- Same restart rules as stocks: saved coins are skipped, errors are retried, `--retry-missing` retries not-found ones.
  Crypto trades every day, so it fetches 13 years per request. The list takes a few minutes.
- Read offline with `closes("BTC", kind="crypto")` from `investing_data.local`. Search them with
  `POST /api/stock_search {"q": "bit", "kind": "crypto"}`. The scoring uses a coin's own history when a holding's
  name is its symbol and `data/crypto/<SYMBOL>.csv` exists.
- The page does not offer crypto at the moment (it was removed from the holdings dropdown), so nothing on the page
  uses these files yet.
