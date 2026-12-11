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

    def scene_levels(self) -> dict[str, int]:
        """Scene entity id to level number, for the scenes the current controller steps through."""
        if self.level_scenes is None:
            return {}
        return {self.level_scenes.format(level): level for level in LEVELS}

    def layout_at(self, when: dt.datetime) -> int:
        """Which arrangement of fixtures the room had: data from different layouts is not comparable."""
        return sum(change <= when for change in self.layout_changes)

    def entities(self) -> set[str]:
        return {self.occupancy, *self.lights, *self.context.values(), *self.scene_levels()}


@dataclass(frozen=True)
class House:
    timezone: ZoneInfo
    rooms: tuple[Room, ...]
    controller_accounts: frozenset[str]
    indications: dict[tuple[int, ...], str]
    location: tuple[float, float] | None

    def lights(self) -> set[str]:
        return {light for room in self.rooms for light in room.lights}

    def own_controls(self) -> set[str]:
        return set().union(*(room.own_controls for room in self.rooms))

    def entities(self) -> set[str]:
        return set().union(*(room.entities() for room in self.rooms))


def load(path: Path) -> House:
    """Read room definitions from TOML. Context named at the top level applies to every room.

    `controller_accounts` lists the Home Assistant user ids the lighting controller acts through, so
    its changes can be told apart from a person's. A room's `own_controls` are the lights whose own
    wall control is how people are meant to set them; switching any other light at the device is
    treated as a fallback that says nothing about what was wanted. A room's `indicator` is the light
    the controller flashes to give feedback, and the top-level `indications` table names what each
    flashed colour means. With `latitude` and `longitude`, each visit also records where the sun was.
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
        )
        for name, spec in raw["rooms"].items()
    )
    return House(
        timezone=ZoneInfo(raw["timezone"]),
        rooms=rooms,
        controller_accounts=frozenset(raw.get("controller_accounts", [])),
        indications={tuple(colour): meaning for meaning, colour in raw.get("indications", {}).items()},
        location=(raw["latitude"], raw["longitude"]) if "latitude" in raw else None,
    )
