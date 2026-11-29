"""Load enabled providers on demand, including their declared dependencies."""

from __future__ import annotations

import json
import os
from datetime import date
from importlib import import_module
from pathlib import Path

from .contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, Provider

BACKTEST_DIR = Path(__file__).resolve().parent
DATA_DIR = BACKTEST_DIR.parent / "data"
SEC_FOLDER = "mf_etf_data"
# Where the SEC mutual fund / ETF archive sits when it is kept outside the repo.
SEC_DATA_FALLBACK = Path(r"D:/Documents & Studies/BTech/IITM 15.0/Mutual Funds data")


def sec_data_dir(data_dir: Path | str = DATA_DIR) -> Path:
    """The SEC mutual fund / ETF archive: <data>/mf_etf_data if present, else MP3_SEC_DATA, else the fallback folder
    when it exists. The fallback is a Windows path: on Linux or macOS it would be read as a folder named "D:" inside the
    current directory, and anything written under it would litter the repo, so it is used only where it really exists."""
    local = Path(data_dir) / SEC_FOLDER
    if local.is_dir():
        return local
    configured = os.environ.get("MP3_SEC_DATA")
    if configured:
        return Path(configured)
    return SEC_DATA_FALLBACK if SEC_DATA_FALLBACK.is_dir() else local


class Registry:
    def __init__(self, config: Path | str | None = None, data_dir: Path | str | None = None):
        path = Path(config or os.environ.get("MP3_PROVIDER_CONFIG") or BACKTEST_DIR / "providers.json")
        self.specs = json.loads(path.read_text(encoding="utf-8"))
        self.data_dir = Path(data_dir or os.environ.get("MP3_DATA_DIR") or DATA_DIR)
        self._loaded: dict[str, Provider] = {}

    def provider(self, kind: str, chain: tuple[str, ...] = ()) -> Provider:
        if kind in self._loaded:
            return self._loaded[kind]
        spec = self.specs.get(kind)
        if not spec or not spec.get("enabled", True):
            raise HistoryUnavailable("provider_disabled", f"Historical provider {kind} is not enabled.")
        if kind in chain:
            raise HistoryUnavailable("provider_configuration", f"Circular provider dependency for {kind}.")
        for relative in spec.get("files", []):
            first, _, rest = relative.partition("/")
            path = sec_data_dir(self.data_dir) / rest if first == SEC_FOLDER else self.data_dir / relative
            if not path.is_file():
                raise HistoryUnavailable("data_missing", f"{kind} needs the source file {relative}.")
        dependencies = {}
        for dependency in spec.get("dependencies", []):
            try:
                dependencies[dependency] = self.provider(dependency, (*chain, kind))
            except HistoryUnavailable as error:
                raise HistoryUnavailable("dependency_unavailable", f"{kind} needs {dependency}. {error}") from error
        try:
            instance = import_module(spec["module"]).build(self.data_dir, dependencies)
        except ModuleNotFoundError as error:
            raise HistoryUnavailable("provider_missing", f"The module for {kind} is unavailable.") from error
        except (OSError, ValueError, KeyError) as error:
            raise HistoryUnavailable("source_invalid", f"Could not load {kind}: {error}") from error
        self._loaded[kind] = instance
        return instance

    def history(self, request: AssetRequest, start: date, end: date,
                frequency: str | None = None, *, identity_date: date | None = None) -> HistoricalSeries:
        if start >= end:
            raise ValueError("start must be before end")
        if frequency not in (None, "daily", "monthly", "annual"):
            raise ValueError("frequency must be daily, monthly or annual")
        provider = self.provider(request.kind)
        if frequency == "annual" and not hasattr(provider, "longest_history"):
            raise HistoryUnavailable("unsupported_frequency", f"{request.kind} does not supply annual history.")
        if request.mode not in self.specs[request.kind]["modes"]:
            raise HistoryUnavailable("unsupported_mode", f"{request.mode} is unavailable for {request.kind}.")
        if identity_date is not None and request.kind in ("MUTUAL_FUND", "ETF"):
            return provider.history(request, start, end, frequency, identity_date=identity_date)
        return provider.history(request, start, end, frequency)

    def monthly_return_dates(self, request: AssetRequest, end: date):
        provider = self.provider(request.kind)
        coverage = getattr(provider, "monthly_return_dates", None)
        return coverage(request, end) if coverage is not None else None

    def longest_history(self, request: AssetRequest, frequency: str | None = None) -> HistoricalSeries:
        provider = self.provider(request.kind)
        if request.mode not in self.specs[request.kind]["modes"]:
            raise HistoryUnavailable("unsupported_mode", f"{request.mode} is unavailable for {request.kind}.")
        if not hasattr(provider, "longest_history"):
            raise HistoryUnavailable("unsupported_range", "Automatic date ranges are available for funds.")
        return provider.longest_history(request, frequency)

    def default_frequency(self, kind: str) -> str | None:
        return self.specs.get(kind, {}).get("frequency")

    def latest_date(self, kinds, default: date) -> date:
        dates = [default]
        for kind in set(kinds):
            try:
                provider = self.provider(kind)
                if hasattr(provider, "history_end"):
                    dates.append(provider.history_end())
            except (HistoryUnavailable, OSError, ValueError):
                # Let the requested replay report the error for this holding.
                continue
        return min(dates)

    def capabilities(self) -> list[dict]:
        result = []
        for kind, spec in self.specs.items():
            item = {"kind": kind, "label": spec["label"], "modes": spec["modes"], "available": False}
            try:
                provider = self.provider(kind)
                if hasattr(provider, "industries"):
                    item["identifier_labels"] = provider.industries()
                    item["identifiers"] = list(item["identifier_labels"])
                elif "identifiers" in spec:
                    item["identifiers"] = spec["identifiers"]
                item["available"] = True
            except HistoryUnavailable as error:
                item["reason"] = str(error)
            result.append(item)
        return result
