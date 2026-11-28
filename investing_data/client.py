"""Fetch stock and crypto data from investing.com's own search and historical-data endpoints.

Copied from the Stocktry project (investing.py) and extended so search also returns crypto pairs.
All data stays in RAM as pandas objects; nothing is written to disk.
"""
import time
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


def history(pair_id: int, years: int = HISTORY_YEARS) -> pd.Series:
    """Daily closing prices (date-indexed, ascending) for up to HISTORY_YEARS. Works for stocks and crypto."""
    today = date.today()
    end = today
    rows = []
    while end.year > today.year - years:
        start = date(end.year - CHUNK_YEARS, end.month, min(end.day, 28))
        data = _get(HIST_URL.format(pid=pair_id), {
            "start-date": start.isoformat(), "end-date": end.isoformat(),
            "time-frame": "Daily", "add-missing-rows": "false",
        }).get("data") or []
        if not data:
            break  # reached before listing date
        if len(data) >= ROW_CAP:
            raise RuntimeError(f"investing.com truncated {start}..{end} at {ROW_CAP} rows; lower CHUNK_YEARS")
        rows.extend(data)
        end = start
        time.sleep(0.4)  # be polite
    if not rows:
        raise RuntimeError("no historical data returned")
    s = pd.Series(
        [float(r["last_closeRaw"]) for r in rows],
        index=pd.to_datetime([r["rowDateTimestamp"][:10] for r in rows]),
    )
    return s[~s.index.duplicated()].sort_index()
