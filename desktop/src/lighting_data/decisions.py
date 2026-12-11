"""Decisions: the moments in a stay at which lighting was chosen, and how each choice fared.

Lighting is decided when someone arrives and whenever an occupant does something: presses a button,
changes a light in the app or at its wall control, or changes what is going on in the room, such as
switching the television on. Nothing else is a moment of decision, so whatever the controller changes
by itself in between is not an answer to anything.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

from .rooms import House, Room
from .sun import position
from .visits import SCENE_LEAD, SETTLE, Levels, Timeline, Visit, look

# A choice the occupant replaces this soon was not what they wanted; a later change is a new wish.
CORRECTION = dt.timedelta(minutes=2)
# What an occupant does to the lighting itself, as opposed to what they do in the room.
ADJUSTMENTS = frozenset({"press", "app", "wall"})
# Someone who dims the lights and is gone this soon was switching them off behind them.
ON_THE_WAY_OUT = dt.timedelta(seconds=30)

_INSTANT = dt.timedelta(microseconds=1)
_NOT_GOING = (None, "off", "standby")


@dataclass(frozen=True)
class Decision:
    """One moment of decision and the stretch after it in which nothing else was decided."""

    room: str
    layout: int
    stay: dt.datetime
    moment: dt.datetime
    kinds: tuple[str, ...]
    context: dict[str, str | None]
    changed: dict[str, str]
    before_look: str
    before_level: int | None
    look: str
    level: int | None
    stood: dt.timedelta
    ended_by: str
    wanted_look: str
    wanted_level: int | None
    leaving: bool
    dropped_out: bool
    nobody_home: bool
    deliberate: bool
    sun: tuple[float, float] | None

    @property
    def corrected(self) -> bool:
        """Whether an occupant replaced the lighting chosen here before it had stood for long."""
        return (self.wanted_look, self.wanted_level) != (self.look, self.level)

    @property
    def chosen_by(self) -> str:
        """Who set the lighting at this moment; nobody, when it was simply left as it was."""
        if ADJUSTMENTS & set(self.kinds):
            return "occupant"
        return "controller" if self.kinds == ("arrival",) and self.level is not None else "nobody"


@dataclass(frozen=True)
class _Run:
    first: dt.datetime
    last: dt.datetime
    kinds: tuple[str, ...]


def doing(timeline: Timeline, entity: str, when: dt.datetime) -> str:
    """What an activity entity says is going on; switched off, on standby and unreachable all read as off."""
    value = timeline.at(entity, when)
    return "off" if value in _NOT_GOING else value


def actions(timeline: Timeline, room: Room, start: dt.datetime, end: dt.datetime) -> list[tuple[dt.datetime, str]]:
    """What occupants did from `start` to `end`, in order: each moment with the kind of action."""
    after = start - _INSTANT
    found = [(when, "press") for when in timeline.change_times(room.buttons, after, end)]
    found += [(when, "app") for when in timeline.changed_by((*room.lights, *room.settings), "person", after, end)]
    found += [(when, "wall") for when in timeline.changed_by(room.lights, "wall", after, end)]
    for name, entity in room.activity.items():
        was = doing(timeline, entity, after)
        for when in timeline.change_times((entity,), after, end):
            now = doing(timeline, entity, when)
            if now != was:
                found.append((when, name))
            was = now
    return sorted(found)


def _runs(done: list[tuple[dt.datetime, str]]) -> list[_Run]:
    """Actions that follow each other before the lighting has settled are one adjustment."""
    runs: list[_Run] = []
    for when, kind in done:
        if runs and when - runs[-1].last < SETTLE:
            runs[-1] = _Run(runs[-1].first, when, tuple(sorted({*runs[-1].kinds, kind})))
        else:
            runs.append(_Run(when, when, (kind,)))
    return runs


def decide(timeline: Timeline, room: Room, levels: Levels, visit: Visit, house: House) -> list[Decision]:
    """The decisions made during one stay.

    Someone who walks into a room whose controller is stopped is not met with a choice, so such a
    stay has no decision on arrival. Each decision stands until the next one, until the controller or
    another automation changes the lighting by itself, or until the room empties.
    """
    runs = _runs(actions(timeline, room, visit.start, visit.end))
    # Each point is a moment of decision, when its lighting can be read, and what kind it is.
    points: list[tuple[dt.datetime, dt.datetime, tuple[str, ...]]] = []
    if not visit.stopped:
        read = min(visit.start + SETTLE, visit.end, *(run.first - _INSTANT for run in runs[:1]))
        points.append((visit.start, read, ("arrival",)))
    points += [(run.first, min(run.last + SETTLE, visit.end), run.kinds) for run in runs]
    gone_soon_after = bool(runs) and visit.end - runs[-1].last <= ON_THE_WAY_OUT

    found: list[Decision] = []
    for index, (moment, read, kinds) in enumerate(points):
        arriving = kinds == ("arrival",)
        following = points[index + 1] if index + 1 < len(points) else None
        closes = following[0] if following else visit.end
        ended_by = "+".join(following[2]) if following else "left"
        chosen = look(timeline, room, read)
        standing = (chosen, levels.at(read))
        fired = set(levels.change_times(read, closes - _INSTANT))
        checked = read
        for when in sorted({*timeline.change_times(room.lights, read, closes - _INSTANT), *fired}):
            if (look(timeline, room, when), levels.at(when)) != standing:
                by_controller = when in fired or "controller" in timeline.set_by(room.lights, checked, when)
                closes, ended_by = when, "controller" if by_controller else "automation"
                break
            checked = when
        before = visit.start - SCENE_LEAD if arriving else moment - _INSTANT
        level = levels.chosen_between(visit.start - SCENE_LEAD, read) if arriving else levels.at(read)
        before_level = levels.at(before)
        dimmed = level is not None and before_level is not None and level < before_level
        asked_on = [light for light in room.lights if timeline.asked(light, read) not in (None, "off")]
        found.append(
            Decision(
                room=room.name,
                layout=visit.layout,
                stay=visit.start,
                moment=moment,
                kinds=kinds,
                context=visit.context if arriving else {name: timeline.at(entity, before) for name, entity in room.context.items()},
                changed={name: doing(timeline, room.activity[name], read) for name in kinds if name in room.activity},
                before_look=look(timeline, room, before),
                before_level=before_level,
                look=chosen,
                level=level,
                stood=closes - moment,
                ended_by=ended_by,
                wanted_look=chosen,
                wanted_level=level,
                leaving=not arriving and following is None and gone_soon_after and dimmed,
                # The look is what was asked for; with one of its lights out of reach the room was darker.
                dropped_out=any(timeline.was(light, None, moment, closes) for light in asked_on),
                nobody_home=visit.nobody_home,
                deliberate=house.deliberate_from is not None and moment >= house.deliberate_from,
                sun=position(moment, *house.location) if house.location else None,
            )
        )
    return _with_what_was_wanted(found)


def _with_what_was_wanted(found: list[Decision]) -> list[Decision]:
    """Give each decision the lighting the occupant turned out to want.

    A choice that an occupant adjusts within the correction time was wrong for that moment, and what
    they ended up with is what it should have been. Adjustments that follow each other pass the last
    one back along the chain. Dimming the lights on the way out says nothing against the lighting
    the room had.
    """
    for index in range(len(found) - 2, -1, -1):
        decision, following = found[index], found[index + 1]
        replaced = (
            decision.moment + decision.stood == following.moment
            and bool(ADJUSTMENTS & set(following.kinds))
            and not following.leaving
            and following.moment - decision.moment <= CORRECTION
        )
        if replaced:
            found[index] = replace(decision, wanted_look=following.wanted_look, wanted_level=following.wanted_level)
    return found


def decisions(house: House, timeline: Timeline, found: Iterable[Visit]) -> Iterator[Decision]:
    """Every decision in every visit."""
    rooms = {room.name: (room, Levels.of(timeline, room)) for room in house.rooms}
    for visit in found:
        room, levels = rooms[visit.room]
        yield from decide(timeline, room, levels, visit, house)
