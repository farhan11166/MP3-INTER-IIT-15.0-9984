"""The request cache: one computation for identical requests, copies out, no cached errors."""
import threading
import time

import pytest

from server.cache import memoize_by_payload


def counted():
    calls = []

    @memoize_by_payload(size=2)
    def slow(payload):
        calls.append(1)
        time.sleep(0.05)
        if payload.get("fail"):
            raise ValueError("bad input")
        return {"value": payload["x"], "list": [1, 2]}
    return slow, calls


def test_identical_requests_are_computed_once_and_copied_out():
    slow, calls = counted()
    first = slow({"x": 1, "a": {"b": 2, "c": 3}})
    first["list"].append(99)                                          # a caller changing its copy...
    second = slow({"a": {"c": 3, "b": 2}, "x": 1})                    # ...and the key ignores key order
    assert len(calls) == 1 and second["list"] == [1, 2]


def test_different_requests_and_the_size_limit():
    slow, calls = counted()
    slow({"x": 1}); slow({"x": 2}); slow({"x": 3})                    # size 2: the first is dropped
    slow({"x": 1})
    assert len(calls) == 4


def test_errors_are_not_cached():
    slow, calls = counted()
    for _ in range(2):
        with pytest.raises(ValueError):
            slow({"x": 1, "fail": True})
    assert len(calls) == 2


def test_two_requests_at_the_same_moment_compute_once():
    slow, calls = counted()
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(slow({"x": 7}))) for _ in range(4)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(calls) == 1 and len(answers) == 4 and all(a["value"] == 7 for a in answers)


def test_the_comparison_route_uses_it(monkeypatch):
    import json
    from pathlib import Path
    from server import service
    data = json.loads((Path(__file__).resolve().parents[1] / "data" / "sample_inputs" / "demos" / "d301_funded_pre_retiree.json").read_text(encoding="utf-8"))
    data["compare"] = {"n_draws": 5}
    service.compare_intake.cache_clear()
    seen = []
    real = service.compare
    monkeypatch.setattr(service, "compare", lambda request: seen.append(1) or real(request))
    first, second = service.compare_intake(data), service.compare_intake(json.loads(json.dumps(data)))
    assert len(seen) == 1 and first["overall"] == second["overall"]
