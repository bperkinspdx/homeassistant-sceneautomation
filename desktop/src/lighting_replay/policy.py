"""Derive a room's looks and its lighting policy from the decisions people made.

A look is one way of lighting a room. The looks a room is given are the ones its occupants turned out
to want, ordered from darkest to brightest so that "brighter" and "dimmer" each have a next step.
The policy says which of them to apply when someone arrives in each time-of-day slot.

Usage: python -m lighting_replay.policy --decisions <decisions.parquet> --rooms <rooms.toml> --out <policy.json>
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import pyarrow.parquet as pq

from lighting_data.rooms import load

Decision = dict

# A look wanted fewer times than this, and for less time, was a passing arrangement, not one of
# the ways the room is lit.
_SEEN_OFTEN = 3
_STOOD_LONG = 3600.0
_FULL = 255
_UNKNOWN = "?"


@dataclass(frozen=True)
class Look:
    """One way of lighting a room, with how much the household used it."""

    lights: dict[str, str]
    wanted: int
    stood_s: float

    @property
    def text(self) -> str:
        return ";".join(f"{light}={value}" for light, value in self.lights.items())

    @property
    def brightness(self) -> float:
        """How much light the look gives, counting each light from 0 when off to 1 when fully on."""
        return sum(_level(value) for value in self.lights.values())


def _level(value: str) -> float:
    if value == "off":
        return 0.0
    brightness = value.partition("/")[0].partition("@")[2]
    return int(brightness) / _FULL if brightness else 1.0


def _lights(look: str) -> dict[str, str]:
    return dict(part.split("=", 1) for part in look.split(";"))


def teaches(decision: Decision) -> bool:
    """Whether a decision shows lighting somebody wanted while they were in the room."""
    chosen = decision["chosen_by"] != "nobody" or decision["corrected"]
    return chosen and not decision["leaving"] and not decision["nobody_home"]


def with_known_lights(decisions: list[Decision]) -> tuple[list[Decision], list[str]]:
    """The decisions whose look is fully known, and the lights nothing is known about.

    A light whose value is unknown at every decision was out of reach the whole time: the history
    says nothing about it, so it is left out of the room's looks. A decision at which some other
    light is unknown cannot say what the room looked like and is left out itself.
    """
    values: dict[str, set[str]] = defaultdict(set)
    for decision in decisions:
        for light, value in _lights(decision["wanted_look"]).items():
            values[light].add(value)
    never_known = sorted(light for light, seen in values.items() if seen == {_UNKNOWN})
    found = []
    for decision in decisions:
        lights = {light: value for light, value in _lights(decision["wanted_look"]).items() if light not in never_known}
        if _UNKNOWN not in lights.values():
            found.append(decision | {"wanted_look": ";".join(f"{light}={value}" for light, value in lights.items())})
    return found, never_known


def ladder(decisions: list[Decision]) -> tuple[list[Look], int]:
    """The looks a room is lit with, darkest first, and how many passing arrangements were left out.

    Every look that was wanted often or stood for long is kept, and so is having everything off,
    which is where "dimmer" has to be able to end.
    """
    wanted: Counter = Counter()
    stood: dict[str, float] = defaultdict(float)
    for decision in decisions:
        wanted[decision["wanted_look"]] += 1
        if not decision["corrected"]:
            stood[decision["wanted_look"]] += decision["stood_s"]
    found = [Look(_lights(text), count, stood[text]) for text, count in wanted.items()]
    kept = [look for look in found if look.wanted >= _SEEN_OFTEN or look.stood_s >= _STOOD_LONG or look.brightness == 0]
    if found and not any(look.brightness == 0 for look in kept):
        kept.append(Look({light: "off" for light in found[0].lights}, 0, 0.0))
    return sorted(kept, key=lambda look: (look.brightness, look.text)), len(found) - len([look for look in kept if look.wanted])


def arrival_choices(decisions: list[Decision], looks: list[Look]) -> dict[str, int]:
    """For each time-of-day slot, the look most often wanted on arrival, as its place in the ladder."""
    place = {look.text: index for index, look in enumerate(looks)}
    by_slot: dict[str, Counter] = defaultdict(Counter)
    for decision in decisions:
        slot = decision.get("context_time_of_day")
        if decision["kinds"] == "arrival" and slot and decision["wanted_look"] in place:
            by_slot[slot][place[decision["wanted_look"]]] += 1
    # Between looks wanted equally often, the brighter one: a room lit too brightly is less trouble
    # than one lit too dimly.
    return {slot: max(counts, key=lambda index: (counts[index], index)) for slot, counts in sorted(by_slot.items())}


def derive(decisions: list[Decision], layouts: dict[str, int]) -> dict:
    """The policy for every room, from the decisions made in the room's present layout."""
    rooms = {}
    for room, layout in layouts.items():
        taught = [d for d in decisions if d["room"] == room and d["layout"] == layout and teaches(d)]
        own, never_known = with_known_lights(taught)
        looks, passing = ladder(own)
        rooms[room] = {
            "layout": layout,
            "decisions": len(own),
            "passing_looks": passing,
            "lights_never_known": never_known,
            "looks": [
                {"lights": look.lights, "brightness": round(look.brightness, 2), "wanted": look.wanted, "stood_hours": round(look.stood_s / 3600, 1)}
                for look in looks
            ],
            "arrival": arrival_choices(own, looks),
        }
    return {"rooms": rooms}


def report(policy: dict) -> str:
    lines = []
    for room, found in policy["rooms"].items():
        looks = found["looks"]
        lines.append(
            f"{room} (layout {found['layout']}): {len(looks)} looks from {found['decisions']} decisions, "
            f"{found['passing_looks']} passing arrangements left out"
        )
        if found["lights_never_known"]:
            lines.append("   never within reach, so not part of any look: " + ", ".join(found["lights_never_known"]))
        for index, look in enumerate(looks):
            lit = [f"{light.split('.')[-1]}{value[2:]}" for light, value in look["lights"].items() if value != "off"]
            slots = [slot for slot, chosen in found["arrival"].items() if chosen == index]
            lines.append(
                f"   {index}: {', '.join(lit) or 'everything off':<70} wanted {look['wanted']:>4}x, stood {look['stood_hours']:>6.1f} h"
                + (f"   on arrival in: {', '.join(slots)}" if slots else "")
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--decisions", type=Path, required=True, help="Parquet file of decisions")
    parser.add_argument("--rooms", type=Path, required=True, help="TOML file that defines the rooms")
    parser.add_argument("--out", type=Path, required=True, help="JSON file to write the policy to")
    args = parser.parse_args(argv)

    now = dt.datetime.now(dt.UTC)
    layouts = {room.name: room.layout_at(now) for room in load(args.rooms).rooms}
    policy = derive(pq.read_table(args.decisions).to_pylist(), layouts)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the target and moved into place, so a reader never opens a half-written policy.
    incoming = args.out.with_name(args.out.name + ".incoming")
    incoming.write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
    os.replace(incoming, args.out)
    print(report(policy))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
