"""How an indexed annuity credits its index: once a contract year, on the anniversary.

    credited = min(max(participation * index price return over the year, floor), cap)

The contract value is multiplied by (1 + credited) on each anniversary and stays flat in between. The anniversary
is the day the contract starts (the first date of the replay). Price return is the right basis: these contracts
credit the index price, not its dividends.
"""
from __future__ import annotations

from datetime import date


def credited_rate(index_return: float, cap: float, floor: float, participation: float) -> float:
    """The rate one contract year credits for a given index price return."""
    if cap < floor:
        raise ValueError("cap must be at least the floor")
    if participation < 0:
        raise ValueError("participation must not be negative")
    return min(max(participation * index_return, floor), cap)


def credited_levels(index: list[tuple[date, float]], cap: float, floor: float, participation: float,
                    start_level: float = 100.0) -> list[tuple[date, float]]:
    """Contract value at every month end of `index` (consecutive month ends, the first is the start date).

    The value steps up on each 12-month anniversary and is flat in between, so the last part of a year that has
    not reached its anniversary yet earns nothing, as in a real contract."""
    levels, value = [], start_level
    for i, (day, level) in enumerate(index):
        if i and i % 12 == 0:
            value *= 1 + credited_rate(level / index[i - 12][1] - 1, cap, floor, participation)
        levels.append((day, value))
    return levels
