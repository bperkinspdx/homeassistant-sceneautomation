"""Predictors of the lighting a visit will settle on, each seeing only the room's earlier visits."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable

Visit = dict
Predictor = Callable[[list[Visit], Visit], str | None]

# Inputs grouped by where they come from, so a replay can show what each group adds.
GROUPS = {
    "clock": ("time_of_day", "hour", "weekend"),
    "memory": ("previous", "since_previous"),
    "light": ("lux",),
    "sun": ("sun", "sun_side"),
    "media": ("tv",),
    "mode": ("auto_mode", "blocked"),
}


def label(visit: Visit) -> str:
    """What a visit settled on: the level and the look together, since either alone can hide a change."""
    return f"{visit['settled_level']}|{visit['settled_look']}"


def chosen(visit: Visit) -> str:
    """What the current controller applied on arrival, in the same form as a label."""
    return f"{visit['entry_level']}|{visit['entry_look']}"


def _bucket(value: float, edges: tuple[float, ...]) -> str:
    return str(sum(value >= edge for edge in edges))


def inputs(visit: Visit, last: Visit | None) -> dict[str, str]:
    """A visit's context as named categories, given the room's visit before it.

    A context the room does not have is simply absent.
    """
    found = {
        "time_of_day": visit["context_time_of_day"],
        "hour": str(int(visit["local_hour"] // 2)),
        "weekend": str(visit["weekday"] >= 5),
        "tv": visit.get("context_tv"),
        "auto_mode": visit.get("context_auto_mode"),
        "blocked": visit.get("context_blocked"),
    }
    if visit.get("context_lux") is not None:
        # Light is perceived on a ratio scale, so the buckets widen as it gets brighter.
        found["lux"] = _bucket(math.log10(max(float(visit["context_lux"]), 0.1)), (0.0, 0.5, 1.0, 1.5, 2.0))
    if visit.get("sun_elevation") is not None:
        # The edges separate night, twilight, a low sun that reaches deep into rooms, and full day.
        found["sun"] = _bucket(visit["sun_elevation"], (-6.0, 0.0, 10.0, 25.0))
        found["sun_side"] = "east" if visit["sun_azimuth"] < 180 else "west"
    if last is not None:
        away = (visit["start"] - last["end"]).total_seconds()
        found["previous"] = label(last)
        found["since_previous"] = _bucket(away, (600, 3600, 4 * 3600))
    return {name: value for name, value in found.items() if value is not None}


def controller(earlier: list[Visit], visit: Visit) -> str | None:
    """The current controller's own choice, as the yardstick."""
    return chosen(visit)


def clock(earlier: list[Visit], visit: Visit) -> str | None:
    """The most common outcome for this time-of-day slot: the best a clock-only rule can learn."""
    same_slot = [label(v) for v in earlier if v["context_time_of_day"] == visit["context_time_of_day"]]
    pool = same_slot or [label(v) for v in earlier]
    return Counter(pool).most_common(1)[0][0] if pool else None


def previous(earlier: list[Visit], visit: Visit) -> str | None:
    """Whatever the room settled on last time."""
    return label(earlier[-1]) if earlier else None


def nearest(names: tuple[str, ...]) -> Predictor:
    """A predictor that lets earlier visits vote, each weighted by how much of its context matches.

    The weight grows fourfold per matching input, so the visits that match most decide and the rest
    only break ties. Earlier visits count the same however long ago they were.
    """

    def predict(earlier: list[Visit], visit: Visit) -> str | None:
        last = earlier[-1] if earlier else None
        wanted = {name: value for name, value in inputs(visit, last).items() if name in names}
        votes: dict[str, float] = defaultdict(float)
        for before, past in zip([None, *earlier], earlier, strict=False):
            context = inputs(past, before)
            matches = sum(context.get(name) == value for name, value in wanted.items())
            votes[label(past)] += 4.0**matches
        return max(votes, key=votes.__getitem__) if votes else None

    return predict
