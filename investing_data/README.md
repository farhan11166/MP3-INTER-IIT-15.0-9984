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
.venv/bin/python -m investing_data.download --years 15     # then everything
```

- Options: `--tickers AAPL MSFT`, `--limit N`, `--years N` (default 51; 15 is about 3x faster), `--workers N` (default 3),
  `--retry-missing`.
- It can be stopped and restarted. Saved tickers are skipped and failures are retried. `data/stocks/_index.csv`
  lists every ticker with ok / not_found / error, the investing.com name, row count and date range.
- Speed is about 8 seconds per stock at 15 years (22 seconds at 51), so the full list takes roughly 8 to 20 hours with
  3 workers. Run it overnight, and keep `--workers` at 3 or less to avoid being rate limited. If it starts returning
  403, wait and run it again.
- The files are not read by the backtest yet. Listed stocks still map to the Fama-French industry portfolios.
