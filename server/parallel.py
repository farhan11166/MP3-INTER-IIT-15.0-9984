"""Several cores for the slow calculations.

Python threads take turns on one core, so a page that asks for eight analyses at once used to wait for all of them
on a single core. Here the slow ones run in worker processes instead: the same functions with the same inputs, so
the answers are the same; they only arrive sooner.

  run(function, payload)        one call in a worker process; the caller waits for the answer
  map_jobs(function, jobs)      function(job) for every job, in order, spread over the workers
  start() / stop()              the server starts the workers before it listens, and stops them on exit

Everything falls back to running in-line: with one core, with LPL_WORKERS=0, inside a worker (no nesting), or if the
worker processes cannot be started or die. LPL_WORKERS=<n> sets the number of workers."""
from __future__ import annotations

import multiprocessing
import os
import signal
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

MAX_WORKERS = 16
_lock = threading.Lock()
_pool: ProcessPoolExecutor | None = None
_in_worker = False
_stopped = False   # set by stop(): the server is going down, so nothing new is started


def _leave_with_parent(parent, parent_id: int) -> None:
    """End this worker when the process that started it is gone (killed outright, say), so none is left behind."""
    while True:
        time.sleep(2.0)
        if os.getppid() != parent_id or (parent is not None and not parent.is_alive()):
            os._exit(0)


def _worker_start() -> None:
    global _in_worker
    _in_worker = True
    signal.signal(signal.SIGINT, signal.SIG_IGN)   # Ctrl+C stops the server, which then stops its workers
    threading.Thread(target=_leave_with_parent, args=(multiprocessing.parent_process(), os.getppid()), daemon=True).start()


def workers() -> int:
    """How many worker processes to use: LPL_WORKERS when set (0 turns them off), otherwise one per core but one."""
    try:
        return max(0, min(MAX_WORKERS, int(os.environ["LPL_WORKERS"])))
    except (KeyError, ValueError):
        return max(0, min(MAX_WORKERS, (os.cpu_count() or 1) - 1))


def _get() -> ProcessPoolExecutor | None:
    global _pool
    with _lock:
        if _pool is None:
            count = workers()
            if _in_worker or _stopped or count < 2:
                return None
            # fork where it exists: the workers start with the modules and data already loaded, and a script that
            # calls into this needs no "if __name__ == '__main__'" guard
            context = multiprocessing.get_context("fork") if "fork" in multiprocessing.get_all_start_methods() else None
            try:
                _pool = ProcessPoolExecutor(max_workers=count, mp_context=context, initializer=_worker_start)
            except (OSError, ValueError):
                return None
        return _pool


def _drop(pool: ProcessPoolExecutor) -> None:
    """Forget a pool whose workers died; the next call starts a new one. When they died because the server is
    stopping, say so instead of letting the caller redo the work in-line."""
    global _pool
    if _stopped:
        raise RuntimeError("The server is stopping")
    with _lock:
        if _pool is pool:
            _pool = None
    pool.shutdown(wait=False, cancel_futures=True)


def run(function, *args):
    """function(*args), in a worker process when there are workers. An error the function raises is raised here."""
    pool = _get()
    if pool is None:
        return function(*args)
    try:
        future = pool.submit(function, *args)
    except (BrokenProcessPool, RuntimeError, OSError):   # the pool could not take the job: nothing has run yet
        _drop(pool)
        return function(*args)
    try:
        return future.result()
    except BrokenProcessPool:
        _drop(pool)
        return function(*args)


def map_jobs(function, jobs) -> list:
    """[function(job) for job in jobs], spread over the workers when there are several jobs."""
    jobs = list(jobs)
    pool = _get() if len(jobs) > 1 else None
    if pool is None:
        return [function(job) for job in jobs]
    try:
        return list(pool.map(function, jobs))
    except BrokenProcessPool:
        _drop(pool)
        return [function(job) for job in jobs]


DRAWS_PER_JOB = 10   # fewer draws than this per worker is not worth sending
MAX_JOBS = 8


def _blocks_job(job: tuple) -> list:
    client, current, options, draws = job
    import recommend  # noqa: F401  (puts projections/new on sys.path)
    from projection import run_options
    return [run_options(client, current, options, [draw]) for draw in draws]


def draw_blocks(client: dict, current: list[dict], options: dict, draws: list[dict]):
    """run_options(client, current, options, [draw]) for every simulated market in `draws`, yielded in order. The
    draws do not depend on each other, so they are projected in several worker processes at once; the caller adds
    the results up in the same order as before, so its totals are the same."""
    jobs = min(MAX_JOBS, workers(), len(draws) // DRAWS_PER_JOB)
    if jobs < 2 or _get() is None:
        for draw in draws:
            yield _blocks_job((client, current, options, [draw]))[0]
        return
    size = -(-len(draws) // jobs)
    parts = [draws[i:i + size] for i in range(0, len(draws), size)]
    for part in map_jobs(_blocks_job, [(client, current, options, part) for part in parts]):
        yield from part


def _ready(_) -> bool:
    return True


def start() -> int:
    """Start the workers now and return how many there are (0: everything runs in-line). The server calls this before
    it starts listening, so the processes are created while it still has a single thread."""
    pool = _get()
    if pool is None:
        return 0
    try:
        list(pool.map(_ready, range(workers())))
    except (BrokenProcessPool, OSError):
        _drop(pool)
        return 0
    return workers()


def stop() -> None:
    """Stop the workers at once, including any that are mid-calculation."""
    global _pool, _stopped
    with _lock:
        pool, _pool, _stopped = _pool, None, True
    if pool is None:
        return
    for process in list((getattr(pool, "_processes", None) or {}).values()):
        process.terminate()
    pool.shutdown(wait=False, cancel_futures=True)
