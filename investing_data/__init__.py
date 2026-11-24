"""Stock and crypto prices from investing.com, kept in RAM (copied from the Stocktry project).

Needs `curl_cffi` and `pandas`. See README.md in this folder.
"""
from . import store
from .client import history, search
from .returns import PERIOD_NAMES, returns

__all__ = ["search", "history", "returns", "PERIOD_NAMES", "store"]
