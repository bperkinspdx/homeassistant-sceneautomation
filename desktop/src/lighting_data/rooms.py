"""The house as the training data sees it: which entities make up each room."""

from __future__ import annotations

import datetime as dt
import tomllib
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

LEVELS = range(9)


@dataclass(frozen=True)
class Room:
    name: str
    occupancy: str
    clear_delay: dt.timedelta
    lights: tuple[str, ...]
    own_controls: frozenset[str]
    indicator: str | None
    context: dict[str, str]
    level_scenes: str | None
    layout_changes: tuple[dt.datetime, ...]
    sensors: dict[str, str]
    stopped: str | None
    buttons: tuple[str, ...]
    activity: dict[str, str]
    settings: tuple[str, ...]

    def scene_levels(self) -> dict[str, int]:
        """Scene entity id to level number, for the scenes the current controller steps through."""
        if self.level_scenes is None:
            return {}
        return {self.level_scenes.format(level): level for level in LEVELS}

    def layout_at(self, when: dt.datetime) -> int:
        """Which arrangement of fixtures the room had: data from different layouts is not comparable."""
        return sum(change <= when for change in self.layout_changes)

    def entities(self) -> set[str]:
        found = {self.occupancy, *self.lights, *self.context.values(), *self.scene_levels(), *self.sensors.values()}
        found |= {*self.buttons, *self.activity.values()}
        return found | ({self.stopped} if self.stopped else set())


@dataclass(frozen=True)
class Departure:
    """How the household says it is leaving the house empty, and what shows that someone is back."""

    signal: str
    signalled: frozenset[str]
    back: str
    returned: str
    grace: dt.timedelta


@dataclass(frozen=True)
class House:
    timezone: ZoneInfo
    rooms: tuple[Room, ...]
    controller_accounts: frozenset[str]
    indications: dict[tuple[int, ...], str]
    location: tuple[float, float] | None
    nobody_home: Departure | None
    deliberate_from: dt.datetime | None

    def lights(self) -> set[str]:
        return {light for room in self.rooms for light in room.lights}

    def own_controls(self) -> set[str]:
        return set().union(*(room.own_controls for room in self.rooms))

    def buttons(self) -> set[str]:
        return {button for room in self.rooms for button in room.buttons}

    def entities(self) -> set[str]:
        found = set().union(*(room.entities() for room in self.rooms))
        return found | ({self.nobody_home.signal, self.nobody_home.back} if self.nobody_home else set())


def load(path: Path) -> House:
    """Read room definitions from TOML. Context named at the top level applies to every room.

    `controller_accounts` lists the Home Assistant user ids the lighting controller acts through, so
    its changes can be told apart from a person's. A room's `own_controls` are the lights whose own
    wall control is how people are meant to set them; switching any other light at the device is
    treated as a fallback that says nothing about what was wanted. A room's `indicator` is the light
    the controller flashes to give feedback, and the top-level `indications` table names what each
    flashed colour means. With `latitude` and `longitude`, each visit also records where the sun was.

    A room's `sensors` name the separate detectors in it, so a visit can record which of them saw
    it; `stopped` is the entity that is on while the controller leaves the room alone. The top-level
    `nobody_home` table gives the entity states with which the household signals that it is leaving
    (`after`), the one that shows someone is back (`until`), and `grace_seconds` during which
    people are still on their way out.

    What occupants do is read from a room's `buttons`, event entities whose state is the time of the
    last press that asked the controller for something; from its `activity` entities, such as a
    television, whose state says what is going on in the room; and from a person changing a light or
    one of the room's own context entities in the app. `corrections_deliberate_from` is the moment
    from which the household corrects lighting on purpose, knowing that it is being learned from.
    """
    with path.open("rb") as file:
        raw = tomllib.load(file)
    shared = raw.get("context", {})
    rooms = tuple(
        Room(
            name=name,
            occupancy=spec["occupancy"],
            clear_delay=dt.timedelta(seconds=spec["clear_delay_seconds"]),
            lights=tuple(spec["lights"]),
            own_controls=frozenset(spec.get("own_controls", [])),
            indicator=spec.get("indicator"),
            context={**shared, **spec.get("context", {})},
            level_scenes=spec.get("level_scenes"),
            layout_changes=tuple(sorted(dt.datetime.fromisoformat(text) for text in spec.get("layout_changes", []))),
            sensors=dict(spec.get("sensors", {})),
            stopped=spec.get("stopped"),
            buttons=tuple(spec.get("buttons", [])),
            activity=dict(spec.get("activity", {})),
            settings=tuple(spec.get("context", {}).values()),
        )
        for name, spec in raw["rooms"].items()
    )
    leaving = raw.get("nobody_home")
    deliberate = raw.get("corrections_deliberate_from")
    return House(
        timezone=ZoneInfo(raw["timezone"]),
        rooms=rooms,
        controller_accounts=frozenset(raw.get("controller_accounts", [])),
        indications={tuple(colour): meaning for meaning, colour in raw.get("indications", {}).items()},
        location=(raw["latitude"], raw["longitude"]) if "latitude" in raw else None,
        nobody_home=leaving
        and Departure(
            signal=leaving["after"]["entity"],
            signalled=frozenset(leaving["after"]["states"]),
            back=leaving["until"]["entity"],
            returned=leaving["until"]["state"],
            grace=dt.timedelta(seconds=leaving["grace_seconds"]),
        ),
        deliberate_from=dt.datetime.fromisoformat(deliberate) if deliberate else None,
    )
