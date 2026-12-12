"""Watched arrivals: what the integration saw in rooms it does not control yet.

Each time someone arrives, the integration reports the lighting the room ended up with and the look
its policy names for that moment. Beside the decision the tables hold for the same arrival, that
shows how the policy would have fared before it is trusted with any light: where the room showed
something else, did the occupant leave it alone or change it?
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from .decisions import Decision
from .events import read_events

EVENT = "scene_automation_decision"
# The integration and the tables read an arrival off the same occupancy sensor, so their times for
# it differ only by how each rounds.
_SAME_ARRIVAL = dt.timedelta(seconds=5)


@dataclass(frozen=True)
class Watched:
    moment: dt.datetime
    room: str
    slot: str | None
    look: dict[str, str]
    policy_look: int | None
    would_choose: dict[str, str] | None
    agrees: bool | None
    decision: dt.datetime | None = None
    corrected: bool | None = None


def read_watched(archive: Path) -> list[Watched]:
    """Every arrival the integration reported, in time order."""
    found = [
        Watched(
            moment=dt.datetime.fromisoformat(data["moment"]) if data.get("moment") else fired,
            room=data["room"],
            slot=data.get("slot"),
            look=data.get("look") or {},
            policy_look=data.get("policy_look"),
            would_choose=data.get("would_choose"),
            agrees=data.get("agrees"),
        )
        for _, fired, data in read_events(archive, [EVENT])
        if data.get("kind") == "arrival" and data.get("room")
    ]
    return sorted(found, key=lambda arrival: arrival.moment)


def linked(watched: Iterable[Watched], made: Iterable[Decision]) -> list[Watched]:
    """Give each watched arrival the tables' decision for the same arrival, and whether an occupant corrected it."""
    arrivals: dict[str, list[Decision]] = {}
    for decision in made:
        if decision.kinds == ("arrival",):
            arrivals.setdefault(decision.room, []).append(decision)
    found = []
    for arrival in watched:
        near = [d for d in arrivals.get(arrival.room, []) if abs(d.moment - arrival.moment) <= _SAME_ARRIVAL]
        if near:
            same = min(near, key=lambda d: abs(d.moment - arrival.moment))
            arrival = replace(arrival, decision=same.moment, corrected=same.corrected)
        found.append(arrival)
    return found
