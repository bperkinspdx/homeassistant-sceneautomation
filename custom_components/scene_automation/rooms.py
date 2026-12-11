"""The rooms the integration watches, read from the same definitions the lighting history uses."""

from __future__ import annotations

import datetime as dt
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Room:
    name: str
    occupancy: str
    clear_delay: dt.timedelta
    lights: tuple[str, ...]
    stopped: str | None


@dataclass(frozen=True)
class House:
    rooms: tuple[Room, ...]
    time_of_day: str | None


def load(path: Path) -> House:
    """Read the room definitions.

    A room's `stopped` entity is on while lighting automation is switched off there; the shared
    `time_of_day` context entity names the current slot of the day.
    """
    with path.open("rb") as file:
        raw = tomllib.load(file)
    rooms = tuple(
        Room(
            name=name,
            occupancy=spec["occupancy"],
            clear_delay=dt.timedelta(seconds=spec["clear_delay_seconds"]),
            lights=tuple(spec["lights"]),
            stopped=spec.get("stopped"),
        )
        for name, spec in raw["rooms"].items()
    )
    return House(rooms=rooms, time_of_day=raw.get("context", {}).get("time_of_day"))
