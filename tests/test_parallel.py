"""The worker processes (server/parallel.py): the same answers as running in-line, in the same order, and a clean
fall back when there are no workers."""
import json
from pathlib import Path

import pytest

from server import parallel

ROOT = Path(__file__).resolve().parents[1]
# these tests start worker processes on purpose from a test run that already has other threads (see conftest.py)
pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")


def _square(n):
    return n * n


def _fail(n):
    raise ValueError(f"bad input {n}")


@pytest.fixture
def workers(monkeypatch):
    """A fresh pool with a set number of workers, stopped afterwards."""
    def start(count):
        monkeypatch.setenv("LPL_WORKERS", str(count))
        monkeypatch.setattr(parallel, "_pool", None)
        monkeypatch.setattr(parallel, "_stopped", False)
    yield start
    parallel.stop()
    parallel._stopped = False


def test_jobs_come_back_in_order_with_and_without_workers(workers):
    for count in (0, 3):
        workers(count)
        assert parallel.map_jobs(_square, range(20)) == [n * n for n in range(20)]
        assert parallel.run(_square, 7) == 49


def test_an_error_in_a_job_is_raised_to_the_caller(workers):
    workers(3)
    with pytest.raises(ValueError, match="bad input 2"):
        parallel.run(_fail, 2)
    with pytest.raises(ValueError, match="bad input"):
        parallel.map_jobs(_fail, [1, 2, 3])


def test_no_workers_means_no_pool(workers):
    workers(0)
    assert parallel.start() == 0 and parallel._pool is None
    workers(1)   # a single worker would only add overhead
    assert parallel.start() == 0


def test_after_stop_nothing_new_is_started(workers):
    workers(3)
    assert parallel.start() == 3
    parallel.stop()
    assert parallel._get() is None
    assert parallel.map_jobs(_square, [1, 2]) == [1, 4]   # still answers, in-line


def _client():
    return json.loads((ROOT / "data" / "sample_inputs" / "demos" / "d301_funded_pre_retiree.json").read_text(encoding="utf-8"))


def test_the_comparison_is_the_same_on_one_core_and_on_several(workers):
    from server import service
    data = {**_client(), "compare": {"n_draws": 40, "seed": 8}}
    workers(0)
    service.compare_intake.cache_clear()
    alone = service.compare_intake(data)
    workers(4)
    service.compare_intake.cache_clear()
    assert service.compare_intake(data) == alone


def test_the_spending_check_is_the_same_on_one_core_and_on_several(workers):
    from server.withdrawal import PARALLEL_FROM, withdrawal_intake
    data = {**_client(), "withdrawal": {"n_draws": PARALLEL_FROM, "seed": 8}}
    workers(0)
    alone = withdrawal_intake(data)
    workers(4)
    assert withdrawal_intake(data) == alone
