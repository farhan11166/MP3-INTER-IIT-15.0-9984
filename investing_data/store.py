"""In-RAM store of investing.com price histories, downloaded in the background.

Adapted from the in-memory state in Stocktry's app.py, without the FastAPI layer. Nothing touches disk:
a process restart empties the store.

    from investing_data import store, search
    hit = search("bitcoin")[0]
    store.add(hit)                 # starts a background download
    store.wait()                   # optional: block until loading finishes
    store.get(hit["pair_id"])      # {"meta", "status", "closes", "result", "error"}
"""
import threading
from concurrent.futures import ThreadPoolExecutor, wait as _wait

from . import client
from .returns import returns

_pool = ThreadPoolExecutor(max_workers=3)  # few parallel downloads to avoid rate limits
_lock = threading.Lock()
# pair_id -> {"meta": dict, "status": "loading|done|error", "closes": pd.Series|None, "result": dict|None,
#             "error": str|None}
_items: dict[int, dict] = {}
_futures: dict[int, object] = {}


def _load(pid: int):
    try:
        closes = client.history(pid)
        res = returns(closes)
        with _lock:
            if pid in _items:
                _items[pid].update(status="done", closes=closes, result=res, error=None)
    except Exception as e:  # noqa: BLE001
        with _lock:
            if pid in _items:
                _items[pid].update(status="error", error=str(e))


def _submit(pid: int):
    _futures[pid] = _pool.submit(_load, pid)


def add(meta: dict):
    """Add a stock/crypto (a search() result, or any dict with at least "pair_id") and start downloading it."""
    pid = int(meta["pair_id"])
    with _lock:
        _items[pid] = {"meta": dict(meta), "status": "loading", "closes": None, "result": None, "error": None}
        _submit(pid)


def remove(pid: int):
    with _lock:
        _items.pop(pid, None)
        _futures.pop(pid, None)


def clear():
    with _lock:
        _items.clear()
        _futures.clear()


def refresh(only_failed: bool = False):
    """Re-download fresh data for every item (or only the ones that failed)."""
    with _lock:
        ids = [pid for pid, v in _items.items() if not only_failed or v["status"] == "error"]
        for pid in ids:
            _items[pid].update(status="loading", error=None)
            _submit(pid)


def retry(pid: int):
    with _lock:
        if pid not in _items:
            raise KeyError(pid)
        _items[pid].update(status="loading", error=None)
        _submit(pid)


def wait(timeout: float | None = None):
    """Block until every pending download has finished (or timeout seconds pass)."""
    with _lock:
        futs = list(_futures.values())
    _wait(futs, timeout=timeout)


def get(pid: int) -> dict | None:
    with _lock:
        v = _items.get(pid)
        return dict(v) if v else None


def closes(pid: int):
    """The daily closing-price Series for pid, or None if it is not loaded (yet)."""
    v = get(pid)
    return v["closes"] if v else None


def results() -> dict:
    """Snapshot of every item with its period returns, plus loading progress (same shape as Stocktry's /api/results)."""
    with _lock:
        rows = [{**v["meta"], "status": v["status"], "error": v["error"], **(v["result"] or {})}
                for v in _items.values()]
    return {"rows": rows,
            "progress": {"total": len(rows),
                         "done": sum(r["status"] == "done" for r in rows),
                         "failed": sum(r["status"] == "error" for r in rows),
                         "loading": sum(r["status"] == "loading" for r in rows)}}
