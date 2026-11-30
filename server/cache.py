"""A small cache for slow, deterministic requests: the same JSON body gives the same answer, so it is computed once.

The page asks for the after-tax comparison, and the recommender asks for it again for the same portfolios; with this the
second one reuses the first, and if both arrive at the same moment the second waits for the first instead of repeating the
work. Answers are copied on the way out, errors are never cached, and the day is part of the key (contract years and ages
move with the date)."""
from __future__ import annotations

import copy
import functools
import json
import threading
from collections import OrderedDict
from datetime import date


def memoize_by_payload(size: int = 8):
    def decorate(function):
        cache: OrderedDict[str, object] = OrderedDict()
        running: dict[str, threading.Event] = {}
        lock = threading.Lock()

        @functools.wraps(function)
        def wrapper(payload):
            try:
                key = json.dumps([date.today().isoformat(), payload], sort_keys=True, default=str)
            except (TypeError, ValueError):
                return function(payload)
            with lock:
                if key in cache:
                    cache.move_to_end(key)
                    return copy.deepcopy(cache[key])
                waiting = running.get(key)
                if waiting is None:
                    running[key] = threading.Event()
            if waiting is not None:  # the same request is being computed right now: wait for it
                waiting.wait()
                with lock:
                    if key in cache:
                        return copy.deepcopy(cache[key])
                return function(payload)  # that one failed; compute (and raise) here
            try:
                result = function(payload)
                with lock:
                    cache[key] = result
                    while len(cache) > size:
                        cache.popitem(last=False)
                return copy.deepcopy(result)
            finally:
                with lock:
                    running.pop(key).set()

        wrapper.cache_clear = lambda: cache.clear()
        return wrapper
    return decorate
