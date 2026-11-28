"""Fetch stock and crypto data from investing.com's own search and historical-data endpoints.

Copied from the Stocktry project (investing.py) and extended so search also returns crypto pairs.
All data stays in RAM as pandas objects; nothing is written to disk.
"""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pandas as pd
from curl_cffi import requests

SEARCH_URL = "https://www.investing.com/search/service/searchTopBar"
HIST_URL = "https://api.investing.com/api/financialdata/historical/{pid}"
# The endpoint caps each response at 5000 rows. Crypto trades 365 days a year, so 15-year chunks (Stocktry's
# value, fine for stocks) silently lose the newest rows; 13 years is ~4750 calendar days, under the cap.
CHUNK_YEARS = 13
ROW_CAP = 5000
HISTORY_YEARS = 51        # enough to cover a 50Y lookback
US_EXCHANGES = {"NASDAQ", "NYSE", "NYSE American", "AMEX"}
# investing.com "pair_type" values: equities, crypto, etf, indice, fund, bond, currency, commodities, ...
DEFAULT_KINDS = ("equities", "crypto")

_session = requests.Session(impersonate="chrome")


def _request(method, url, retries=5, **kw):
    """Retry on network errors and Cloudflare/rate-limit responses."""
    last = None
    for attempt in range(retries):
        try:
            r = _session.request(method, url, timeout=30, **kw)
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}"
            if r.status_code not in (403, 429, 500, 502, 503, 520, 522):
                break
        except requests.RequestsError as e:
            last = str(e).split(". See")[0]
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"investing.com request failed ({last})")


def search(query: str, kinds=DEFAULT_KINDS) -> list[dict]:
    """Search investing.com. Returns stocks and crypto pairs by default, US stock listings first.

    Each result: pair_id, symbol, name, exchange, country, kind ("equities"/"crypto"/...), us.
    Pass e.g. kinds=("equities",) for stocks only.
    """
    data = _request("POST", SEARCH_URL, data={"search_text": query},
                    headers={"X-Requested-With": "XMLHttpRequest"})
    out = []
    for q in data.get("quotes", []):
        kind = q.get("pair_type")
        if kind not in kinds:
            continue
        out.append({
            "pair_id": q["pairId"], "symbol": q.get("symbol", ""), "name": q.get("name", ""),
            "exchange": q.get("exchange", ""), "country": q.get("flag", ""), "kind": kind,
            "us": kind == "equities" and q.get("exchange") in US_EXCHANGES,
        })
    # Non-US stock listings go last; US stocks and crypto keep investing.com's relevance order (stable sort)
    out.sort(key=lambda x: x["kind"] == "equities" and not x["us"])
    return out


def _get(url, params):
    return _request("GET", url, params=params, headers={"domain-id": "www"})


def _chunk(pair_id, start, end):
    data = _get(HIST_URL.format(pid=pair_id), {
        "start-date": start.isoformat(), "end-date": end.isoformat(),
        "time-frame": "Daily", "add-missing-rows": "false",
    }).get("data") or []
    if len(data) >= ROW_CAP:
        raise RuntimeError(f"investing.com truncated {start}..{end} at {ROW_CAP} rows; lower chunk_years")
    return data


def history(pair_id: int, years: int = HISTORY_YEARS, chunk_years: int = CHUNK_YEARS) -> pd.Series:
    """Daily closing prices (date-indexed, ascending) for up to `years`. Works for stocks and crypto.

    The date range is split into `chunk_years` pieces (the endpoint caps a response at 5000 rows: 18 years of stock
    days fit, crypto needs the default 13) and the pieces are fetched in parallel."""
    today = date.today()
    spans, end = [], today
    while end.year > today.year - years:
        start = date(end.year - chunk_years, end.month, min(end.day, 28))
        spans.append((start, end))
        end = start
    with ThreadPoolExecutor(min(4, len(spans))) as pool:
        rows = [r for part in pool.map(lambda sp: _chunk(pair_id, *sp), spans) for r in part]
    if not rows:
        raise RuntimeError("no historical data returned")
    s = pd.Series(
        [float(r["last_closeRaw"]) for r in rows],
        index=pd.to_datetime([r["rowDateTimestamp"][:10] for r in rows]),
    )
    return s[~s.index.duplicated()].sort_index()
