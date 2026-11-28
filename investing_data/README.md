# investing_data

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
