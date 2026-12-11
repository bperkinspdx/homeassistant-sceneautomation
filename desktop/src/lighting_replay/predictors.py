"""Predictors of the lighting wanted at a decision, each seeing only the room's earlier decisions."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable

Decision = dict
Predictor = Callable[[list[Decision], Decision], str | None]

# Inputs grouped by where they come from, so a replay can show what each group adds.
GROUPS = {
    "clock": ("time_of_day", "hour", "weekend"),
    "memory": ("previous", "since_previous"),
    "light": ("lux",),
    "sun": ("sun", "sun_side"),
    "media": ("tv",),
    "mode": ("auto_mode", "blocked"),
}


def label(decision: Decision) -> str:
    """The lighting that turned out to be wanted: level and look together, since either alone can hide a change."""
    return f"{decision['wanted_level']}|{decision['wanted_look']}"


def chosen(decision: Decision) -> str:
    """The lighting actually applied at the decision, in the same form as a label."""
    return f"{decision['level']}|{decision['look']}"


def _bucket(value: float, edges: tuple[float, ...]) -> str:
    return str(sum(value >= edge for edge in edges))


def inputs(decision: Decision, last: Decision | None) -> dict[str, str]:
    """A decision's context as named categories, given the room's decision before it.

    A context the room does not have is simply absent.
    """
    found = {
        "time_of_day": decision["context_time_of_day"],
        "hour": str(int(decision["local_hour"] // 2)),
        "weekend": str(decision["weekday"] >= 5),
        "tv": decision.get("context_tv"),
        "auto_mode": decision.get("context_auto_mode"),
        "blocked": decision.get("context_blocked"),
    }
    if decision.get("context_lux") is not None:
        # Light is perceived on a ratio scale, so the buckets widen as it gets brighter.
        found["lux"] = _bucket(math.log10(max(float(decision["context_lux"]), 0.1)), (0.0, 0.5, 1.0, 1.5, 2.0))
    if decision.get("sun_elevation") is not None:
        # The edges separate night, twilight, a low sun that reaches deep into rooms, and full day.
        found["sun"] = _bucket(decision["sun_elevation"], (-6.0, 0.0, 10.0, 25.0))
        found["sun_side"] = "east" if decision["sun_azimuth"] < 180 else "west"
    if last is not None:
        ended = last["moment"].timestamp() + last["stood_s"]
        found["previous"] = label(last)
        found["since_previous"] = _bucket(decision["moment"].timestamp() - ended, (600, 3600, 4 * 3600))
    return {name: value for name, value in found.items() if value is not None}


def controller(earlier: list[Decision], decision: Decision) -> str | None:
    """The current controller's own choice, as the yardstick."""
    return chosen(decision)


def clock(earlier: list[Decision], decision: Decision) -> str | None:
    """The most common outcome for this time-of-day slot: the best a clock-only rule can learn."""
    same_slot = [label(d) for d in earlier if d["context_time_of_day"] == decision["context_time_of_day"]]
    pool = same_slot or [label(d) for d in earlier]
    return Counter(pool).most_common(1)[0][0] if pool else None


def previous(earlier: list[Decision], decision: Decision) -> str | None:
    """Whatever was last wanted in the room."""
    return label(earlier[-1]) if earlier else None


def nearest(names: tuple[str, ...]) -> Predictor:
    """A predictor that lets earlier decisions vote, each weighted by how much of its context matches.

    The weight grows fourfold per matching input, so the decisions that match most decide and the
    rest only break ties. Earlier decisions count the same however long ago they were.
    """

    def predict(earlier: list[Decision], decision: Decision) -> str | None:
        last = earlier[-1] if earlier else None
        wanted = {name: value for name, value in inputs(decision, last).items() if name in names}
        votes: dict[str, float] = defaultdict(float)
        for before, past in zip([None, *earlier], earlier, strict=False):
            context = inputs(past, before)
            matches = sum(context.get(name) == value for name, value in wanted.items())
            votes[label(past)] += 4.0**matches
        return max(votes, key=votes.__getitem__) if votes else None

    return predict
