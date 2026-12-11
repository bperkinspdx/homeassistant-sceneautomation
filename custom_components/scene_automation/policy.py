"""The lighting policy: each room's looks from darkest to brightest, and which to apply on arrival."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RoomPolicy:
    looks: tuple[dict[str, str], ...]
    arrival: dict[str, int]

    def on_arrival(self, slot: str | None) -> int | None:
        """The place in the room's looks of the one to apply for a time-of-day slot, if it names one."""
        return self.arrival.get(slot) if slot is not None else None


def load(path: Path) -> dict[str, RoomPolicy]:
    """Read the policy file the desktop derives from the household's decisions."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        name: RoomPolicy(looks=tuple(look["lights"] for look in room["looks"]), arrival=dict(room["arrival"]))
        for name, room in raw["rooms"].items()
    }
