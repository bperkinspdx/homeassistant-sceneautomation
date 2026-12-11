"""Visits: each stay in a room, with what is known about who or what was there."""

from __future__ import annotations

import bisect
import datetime as dt
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass

from .rooms import Departure, House, Room
from .sun import position

# Lights take a moment to follow whoever set them, so lighting is read once that has passed.
SETTLE = dt.timedelta(seconds=15)
# A level scene fired this long before occupancy is still the controller reacting to the same arrival.
SCENE_LEAD = dt.timedelta(seconds=5)

_UNKNOWN = "?"

# Who changed a light: the lighting controller, a person acting through Home Assistant, another
# automation, a person at a wall control the room is meant to be used with, or someone at a device's
# own switch.
CAUSES = ("controller", "person", "automation", "wall", "device")
# Neither a device's own switch, which is a fallback for when the rest is not working, nor the
# controller flashing a light as feedback says anything about the lighting anyone wanted.
_NOT_ASKED = ("device", "indication")


class Timeline:
    """Every recorded change of a set of entities, answering what each one was at a given moment."""

    def __init__(self) -> None:
        self._times: dict[str, list[dt.datetime]] = defaultdict(list)
        self._values: dict[str, list[str | None]] = defaultdict(list)
        self._causes: dict[str, list[str | None]] = defaultdict(list)
        self._decided: dict[str, list[bool]] = defaultdict(list)
        self.begins: dt.datetime | None = None

    def add(self, entity: str, when: dt.datetime, value: str | None, cause: str | None = None) -> None:
        """Record a change and, if known, who made it. Changes of one entity must be added in time order."""
        values = self._values[entity]
        if values and values[-1] == value:
            return
        # Dropping out or coming back is the entity becoming reachable, not someone changing it.
        self._decided[entity].append(value is not None and bool(values) and values[-1] is not None)
        self._times[entity].append(when)
        values.append(value)
        self._causes[entity].append(cause)
        self.begins = when if self.begins is None else min(self.begins, when)

    def at(self, entity: str, when: dt.datetime) -> str | None:
        index = bisect.bisect_right(self._times[entity], when)
        return self._values[entity][index - 1] if index else None

    def asked(self, entity: str, when: dt.datetime) -> str | None:
        """What the entity was last meant to be, whatever was done at its own switch since.

        A value the device reports by itself, as when it comes back after dropping out, was not asked
        for either. Until something has been asked, the first value known stands in.
        """
        values, causes = self._values[entity], self._causes[entity]
        known = bisect.bisect_right(self._times[entity], when)
        for position in range(known - 1, -1, -1):
            if values[position] is not None and causes[position] not in _NOT_ASKED:
                return values[position]
        return next((value for value in values[:known] if value is not None), None)

    def was(self, entity: str, value: str | None, after: dt.datetime, until: dt.datetime) -> bool:
        """Whether the entity had the value at any moment from `after` to `until`."""
        times = self._times[entity]
        held_at_start = max(bisect.bisect_right(times, after) - 1, 0)
        return value in self._values[entity][held_at_start : bisect.bisect_right(times, until)]

    def changes(self, entity: str) -> list[tuple[dt.datetime, str | None]]:
        return list(zip(self._times[entity], self._values[entity], strict=True))

    def change_times(self, entities: tuple[str, ...], after: dt.datetime, until: dt.datetime) -> list[dt.datetime]:
        """Moments in (after, until] at which any of the entities changed."""
        moments: set[dt.datetime] = set()
        for entity in entities:
            times = self._times[entity]
            moments.update(times[bisect.bisect_right(times, after) : bisect.bisect_right(times, until)])
        return sorted(moments)

    def changed_by(
        self, entities: tuple[str, ...], cause: str, after: dt.datetime, until: dt.datetime
    ) -> list[dt.datetime]:
        """Moments in (after, until] at which the cause changed any of the entities."""
        moments: set[dt.datetime] = set()
        for entity in entities:
            times = self._times[entity]
            for index in range(bisect.bisect_right(times, after), bisect.bisect_right(times, until)):
                if self._decided[entity][index] and self._causes[entity][index] == cause:
                    moments.add(times[index])
        return sorted(moments)

    def set_by(self, entities: tuple[str, ...], after: dt.datetime, until: dt.datetime) -> set[str | None]:
        """Who gave the entities the values they took in (after, until], a return from dropping out included."""
        found: set[str | None] = set()
        for entity in entities:
            times = self._times[entity]
            span = slice(bisect.bisect_right(times, after), bisect.bisect_right(times, until))
            found.update(
                cause
                for cause, value in zip(self._causes[entity][span], self._values[entity][span], strict=True)
                if value is not None
            )
        return found

    def causes(self, entities: tuple[str, ...], after: dt.datetime, until: dt.datetime) -> Counter:
        """How many changes of the entities in (after, until] each cause made."""
        counts: Counter = Counter()
        for entity in entities:
            times = self._times[entity]
            span = slice(bisect.bisect_right(times, after), bisect.bisect_right(times, until))
            counts.update(
                cause
                for cause, decided in zip(self._causes[entity][span], self._decided[entity][span], strict=True)
                if decided and cause in CAUSES
            )
        return counts


@dataclass(frozen=True)
class Levels:
    """When the current controller applied which level in a room."""

    times: list[dt.datetime]
    values: list[int]

    @classmethod
    def of(cls, timeline: Timeline, room: Room) -> Levels:
        # A scene's state is the time it last fired.
        fired = sorted(
            (dt.datetime.fromisoformat(value), level)
            for scene, level in room.scene_levels().items()
            for _, value in timeline.changes(scene)
            if value is not None
        )
        return cls([when for when, _ in fired], [level for _, level in fired])

    def at(self, when: dt.datetime) -> int | None:
        index = bisect.bisect_right(self.times, when)
        return self.values[index - 1] if index else None

    def chosen_between(self, earliest: dt.datetime, latest: dt.datetime) -> int | None:
        """The last level applied within the span, or None if the controller did nothing in it."""
        index = bisect.bisect_right(self.times, latest)
        return self.values[index - 1] if index and self.times[index - 1] >= earliest else None

    def change_times(self, after: dt.datetime, until: dt.datetime) -> list[dt.datetime]:
        return self.times[bisect.bisect_right(self.times, after) : bisect.bisect_right(self.times, until)]


@dataclass(frozen=True)
class Visit:
    room: str
    layout: int
    start: dt.datetime
    end: dt.datetime
    context: dict[str, str | None]
    stopped: bool
    nobody_home: bool
    seen_by: tuple[str, ...]
    exit_look: str
    changes_by: dict[str, int]
    indications: dict[str, int]
    sun: tuple[float, float] | None


def occupied_spans(
    changes: list[tuple[dt.datetime, str | None]], clear_delay: dt.timedelta
) -> list[tuple[dt.datetime, dt.datetime]]:
    """Stays in a room, from an occupancy sensor's changes.

    Absences shorter than the clear delay are part of the same stay: the controller keeps the lights
    on across them, so nobody arrives to a fresh choice. A stay still open at the end of the data is
    left out because how it ends is not known yet.
    """
    spans: list[tuple[dt.datetime, dt.datetime]] = []
    arrived: dt.datetime | None = None
    for when, value in changes:
        if value == "on":
            arrived = arrived or when
        elif arrived is not None:
            if spans and arrived - spans[-1][1] < clear_delay:
                spans[-1] = (spans[-1][0], when)
            else:
                spans.append((arrived, when))
            arrived = None
    return spans


def empty_house(timeline: Timeline, departure: Departure | None) -> list[tuple[dt.datetime, dt.datetime]]:
    """The spans in which nobody was home: whatever a sensor reported then was not a person."""
    if departure is None:
        return []
    returns = [when for when, value in timeline.changes(departure.back) if value == departure.returned]
    spans = []
    for when, value in timeline.changes(departure.signal):
        if value in departure.signalled:
            empty_from = when + departure.grace
            back = bisect.bisect_left(returns, empty_from)
            spans.append((empty_from, returns[back] if back < len(returns) else dt.datetime.max.replace(tzinfo=dt.UTC)))
    return spans


def look(timeline: Timeline, room: Room, when: dt.datetime) -> str:
    """The lighting asked for in the room at a moment, as one comparable string."""
    return ";".join(f"{light}={timeline.asked(light, when) or _UNKNOWN}" for light in room.lights)


def describe(
    timeline: Timeline,
    room: Room,
    indications: list[tuple[dt.datetime, str]],
    sun: tuple[float, float] | None,
    start: dt.datetime,
    end: dt.datetime,
    nobody_home: bool = False,
) -> Visit:
    return Visit(
        room=room.name,
        layout=room.layout_at(start),
        start=start,
        end=end,
        context={name: timeline.at(entity, start) for name, entity in room.context.items()},
        stopped=room.stopped is not None and timeline.at(room.stopped, start) == "on",
        nobody_home=nobody_home,
        seen_by=tuple(sorted(name for name, sensor in room.sensors.items() if timeline.was(sensor, "on", start, end))),
        exit_look=look(timeline, room, end),
        changes_by=dict(timeline.causes(room.lights, start - SCENE_LEAD, end)),
        indications=dict(Counter(meaning for when, meaning in indications if start - SCENE_LEAD < when <= end)),
        sun=sun,
    )


def visits(
    house: House, timeline: Timeline, indications: dict[str, list[tuple[dt.datetime, str]]]
) -> Iterator[Visit]:
    """Every visit to every room. `indications` holds, per room, when the controller signalled what."""
    empty = empty_house(timeline, house.nobody_home)
    for room in house.rooms:
        for start, end in occupied_spans(timeline.changes(room.occupancy), room.clear_delay):
            # A stay already under way when the history begins has no arrival to learn from.
            if start == timeline.begins:
                continue
            sun = position(start, *house.location) if house.location else None
            nobody_home = any(left <= start < back for left, back in empty)
            yield describe(timeline, room, indications.get(room.name, []), sun, start, end, nobody_home)
