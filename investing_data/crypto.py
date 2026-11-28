"""Download daily USD closes for the main cryptocurrencies once and save them as CSV files, for offline use.

    .venv/bin/python -m investing_data.crypto                    # the built-in list of about 60 coins
    .venv/bin/python -m investing_data.crypto --symbols BTC ETH  # only these (any symbol investing.com lists)
    .venv/bin/python -m investing_data.crypto --limit 5          # try the first 5
    cd investing_data && ../.venv/bin/python crypto.py --limit 5 # running the file itself works too

Output: data/crypto/<SYMBOL>.csv with columns Date,Close (daily, in US dollars), and data/crypto/_index.csv listing
every symbol tried: ok / not_found / error, with the exchange the prices came from. Stop it any time and run it
again: saved symbols are skipped and only errors are retried (not_found stays; use --retry-missing).

Crypto trades every day, so a year is 365 rows and the endpoint's 5,000-row cap allows 13 years per request."""
import argparse
import csv
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

if __package__:                      # python -m investing_data.crypto
    from . import client
    from .download import FIELDS
else:                                # python crypto.py, run from inside the folder
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from investing_data import client
    from investing_data.download import FIELDS

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/crypto"
INDEX = OUT / "_index.csv"
DEFAULT_YEARS = 20
CHUNK_YEARS = 13
EXCHANGES = ["Bitstamp", "Bitfinex", "Kraken", "Coinbase Pro", "Coinbase", "Binance", "KuCoin", "HTX", "OKX"]  # longest histories first
COINS = {  # symbol: name. A starting list of large, long-lived coins (no stablecoins); add more with --symbols
    "BTC": "Bitcoin", "ETH": "Ethereum", "BNB": "BNB", "SOL": "Solana", "XRP": "XRP", "ADA": "Cardano",
    "DOGE": "Dogecoin", "TRX": "TRON", "AVAX": "Avalanche", "LINK": "Chainlink", "DOT": "Polkadot", "TON": "Toncoin",
    "SHIB": "Shiba Inu", "BCH": "Bitcoin Cash", "LTC": "Litecoin", "UNI": "Uniswap", "XLM": "Stellar",
    "ATOM": "Cosmos", "XMR": "Monero", "ETC": "Ethereum Classic", "ICP": "Internet Computer", "FIL": "Filecoin",
    "HBAR": "Hedera", "APT": "Aptos", "ARB": "Arbitrum", "NEAR": "NEAR Protocol", "VET": "VeChain", "OP": "Optimism",
    "AAVE": "Aave", "ALGO": "Algorand", "INJ": "Injective", "GRT": "The Graph", "MKR": "Maker", "STX": "Stacks",
    "RUNE": "THORChain", "SUI": "Sui", "SEI": "Sei", "EGLD": "MultiversX", "XTZ": "Tezos", "SAND": "The Sandbox",
    "MANA": "Decentraland", "AXS": "Axie Infinity", "THETA": "Theta Network", "FLOW": "Flow", "KAVA": "Kava",
    "ZEC": "Zcash", "DASH": "Dash", "NEO": "Neo", "EOS": "EOS", "IOTA": "IOTA", "CRV": "Curve DAO", "COMP": "Compound",
    "SNX": "Synthetix", "1INCH": "1inch", "BAT": "Basic Attention Token", "ENJ": "Enjin Coin", "ZIL": "Zilliqa",
    "KSM": "Kusama", "QTUM": "Qtum", "POL": "Polygon", "LDO": "Lido DAO", "IMX": "Immutable", "FET": "Fetch.ai",
    "PEPE": "Pepe",
}
_lock = threading.Lock()


def read_index():
    if not INDEX.exists():
        return {}
    with INDEX.open(encoding="utf-8", newline="") as f:
        return {r["ticker"]: r for r in csv.DictReader(f)}


def choose(symbol, hits):
    """The `SYMBOL/USD` pair on the exchange most likely to have the longest history, or None."""
    exact = [h for h in hits if h["kind"] == "crypto" and h["symbol"].upper() == f"{symbol}/USD"]
    if not exact:
        return None
    rank = lambda h: next((i for i, e in enumerate(EXCHANGES) if h["exchange"].startswith(e)), len(EXCHANGES))  # noqa: E731
    return min(exact, key=rank)


def pick(symbol):
    return choose(symbol, client.search(f"{symbol}/USD", kinds=("crypto",)))


def fetch(symbol, years=DEFAULT_YEARS):
    row = {k: "" for k in FIELDS}
    row["ticker"] = symbol
    try:
        hit = pick(symbol)
        if hit is None:
            return {**row, "status": "not_found", "note": f"no {symbol}/USD pair on investing.com"}
        closes = client.history(hit["pair_id"], years=years, chunk_years=CHUNK_YEARS)
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / f"{symbol}.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Date", "Close"])
            for day, close in closes.items():
                w.writerow([day.date().isoformat(), repr(float(close))])
        return {**row, "status": "ok", "pair_id": hit["pair_id"], "name": COINS.get(symbol) or hit["name"],
                "exchange": hit["exchange"], "rows": len(closes), "first": closes.index[0].date(),
                "last": closes.index[-1].date()}
    except Exception as exc:  # noqa: BLE001
        return {**row, "status": "error", "note": str(exc)[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*", help="coin symbols such as BTC ETH (default: the built-in list)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--years", type=int, default=DEFAULT_YEARS, help="years of history per coin")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--retry-missing", action="store_true", help="also retry symbols marked not_found")
    a = ap.parse_args()

    done = read_index()
    skip = {"ok"} if a.retry_missing else {"ok", "not_found"}
    wanted = [s.strip().upper() for s in (a.symbols or COINS) if s.strip()]
    todo = [s for s in wanted if done.get(s, {}).get("status") not in skip]
    todo = todo[: a.limit] if a.limit else todo
    print(f"{len(todo)} to download, {len(done)} already in the index", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)

    def save():
        with INDEX.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerows(sorted(done.values(), key=lambda r: r["ticker"]))

    with ThreadPoolExecutor(a.workers) as pool:
        jobs = [pool.submit(fetch, s, a.years) for s in todo]
        for n, job in enumerate(as_completed(jobs), 1):
            row = job.result()
            with _lock:
                done[row["ticker"]] = row
                if n % 5 == 0 or n == len(jobs):
                    save()
            print(f"{n}/{len(todo)} {row['ticker']} {row['status']} {row['rows']} {row['exchange']} {row['note']}", flush=True)
    save()


if __name__ == "__main__":
    main()
