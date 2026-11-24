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
