"""POST /api/stock_search: stocks whose prices are saved in data/stocks, for the ticker field's dropdown.

Reads data/stocks/_index.csv (written by `python -m investing_data.download`). Only stocks marked ok whose price file
still exists are offered. If the folder is missing (a fresh checkout) the answer is an empty list, so the page just
behaves as before."""
from __future__ import annotations

import csv
from pathlib import Path

STOCKS = Path(__file__).resolve().parent.parent / "data" / "stocks"
MAX_QUERY, MAX_LIMIT = 40, 20
_cache: dict = {"key": None, "rows": []}


def _load() -> list[dict]:
    index = STOCKS / "_index.csv"
    try:
        key = (str(STOCKS), index.stat().st_mtime_ns)
    except OSError:
        return []
    if _cache["key"] != key:
        rows = []
        with index.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("status") == "ok" and (STOCKS / f"{r['ticker']}.csv").is_file():
                    rows.append({"ticker": r["ticker"], "name": " ".join(r.get("name", "").split()), "exchange": r.get("exchange", ""),
                                 "first": r.get("first", ""), "last": r.get("last", ""), "rows": int(r.get("rows") or 0)})
        _cache.update(key=key, rows=rows)
    return _cache["rows"]


def _rank(row: dict, q: str) -> tuple | None:
    """Smaller is better; None when the stock does not match. Ticker matches come before name matches."""
    ticker, name = row["ticker"].upper(), row["name"].upper()
    if ticker == q:
        return (0, len(ticker), ticker)
    if ticker.startswith(q):
        return (1, len(ticker), ticker)
    if any(word.startswith(q) for word in name.replace("-", " ").replace(".", " ").split()):
        return (2, len(ticker), ticker)
    if q in name:
        return (3, len(ticker), ticker)
    return None


def search(payload: dict) -> dict:
    """Body: {q: text typed so far, limit: how many to return (default 8, at most 20)}.
    Answer: {results: [{ticker, name, exchange, first, last}], total: stocks saved, matches: how many matched}."""
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    q = payload.get("q", "")
    if not isinstance(q, str):
        raise ValueError("q must be text")
    limit = payload.get("limit", 8)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be a whole number from 1 to {MAX_LIMIT}")
    q = q.strip().upper()[:MAX_QUERY]
    rows = _load()
    if not q:
        return {"results": [], "total": len(rows), "matches": 0}
    ranked = sorted(((rank, r) for r in rows if (rank := _rank(r, q)) is not None), key=lambda x: x[0])
    keep = ("ticker", "name", "exchange", "first", "last")
    return {"results": [{k: r[k] for k in keep} for _, r in ranked[:limit]], "total": len(rows), "matches": len(ranked)}
