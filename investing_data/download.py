"""Download daily closes for every listed stock once and save them as CSV files, so the app can run offline.

    .venv/bin/python -m investing_data.download                 # whole list in data/equity/cik_ticker_sic.csv
    .venv/bin/python -m investing_data.download --limit 20      # try the first 20
    .venv/bin/python -m investing_data.download --tickers AAPL MSFT

Output: data/stocks/<TICKER>.csv with columns Date,Close (price only, not dividend adjusted), and
data/stocks/_index.csv listing every ticker tried: ok / not_found / error. Stop it any time and run it again:
tickers already saved are skipped, and only errors are retried (not_found stays not_found; use --retry-missing).
"""
import argparse
import csv
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

if __package__:                      # python -m investing_data.download
    from . import client
else:                                # python download.py, run from inside the folder
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from investing_data import client

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "data/equity/cik_ticker_sic.csv"
OUT = ROOT / "data/stocks"
INDEX = OUT / "_index.csv"
FIELDS = ["ticker", "status", "pair_id", "name", "exchange", "rows", "first", "last", "note"]
DEFAULT_YEARS = 35
STOCK_CHUNK_YEARS = 18   # about 4,530 trading days, under the 5,000-row cap
_lock = threading.Lock()


def universe():
    with LIST.open(encoding="utf-8-sig", newline="") as f:
        return [r["ticker"].strip().upper() for r in csv.DictReader(f) if r["ticker"].strip()]


def read_index():
    if not INDEX.exists():
        return {}
    with INDEX.open(encoding="utf-8", newline="") as f:
        return {r["ticker"]: r for r in csv.DictReader(f)}


def pick(ticker):
    """The US-listed equity whose symbol is exactly this ticker (investing.com writes class shares as BRK.B)."""
    wanted = {ticker, ticker.replace("-", "."), ticker.replace("-", "")}
    for hit in client.search(ticker, kinds=("equities",)):
        if hit["us"] and hit["symbol"].upper() in wanted:
            return hit
    return None


def fetch(ticker, years):
    row = {k: "" for k in FIELDS}
    row["ticker"] = ticker
    try:
        hit = pick(ticker)
        if hit is None:
            return {**row, "status": "not_found", "note": "no US listing with this symbol"}
        closes = client.history(hit["pair_id"], years=years, chunk_years=STOCK_CHUNK_YEARS)
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / f"{ticker}.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Date", "Close"])
            for day, close in closes.items():
                w.writerow([day.date().isoformat(), repr(float(close))])
        return {**row, "status": "ok", "pair_id": hit["pair_id"], "name": hit["name"], "exchange": hit["exchange"],
                "rows": len(closes), "first": closes.index[0].date(), "last": closes.index[-1].date()}
    except Exception as exc:  # noqa: BLE001
        return {**row, "status": "error", "note": str(exc)[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers", nargs="*")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--years", type=int, default=DEFAULT_YEARS, help="years of history per stock")
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--retry-missing", action="store_true", help="also retry tickers marked not_found")
    a = ap.parse_args()

    done = read_index()
    skip = {"ok"} if a.retry_missing else {"ok", "not_found"}
    todo = [t for t in (a.tickers or universe()) if done.get(t, {}).get("status") not in skip]
    todo = todo[: a.limit] if a.limit else todo
    print(f"{len(todo)} to download, {len(done)} already in the index", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)

    def save():
        with INDEX.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerows(sorted(done.values(), key=lambda r: r["ticker"]))

    with ThreadPoolExecutor(a.workers) as pool:
        jobs = [pool.submit(fetch, t, a.years) for t in todo]
        for n, job in enumerate(as_completed(jobs), 1):
            row = job.result()
            with _lock:
                done[row["ticker"]] = row
                if n % 10 == 0 or n == len(jobs):
                    save()
            print(f"{n}/{len(todo)} {row['ticker']} {row['status']} {row['rows']} {row['note']}", flush=True)
    save()


if __name__ == "__main__":
    main()
