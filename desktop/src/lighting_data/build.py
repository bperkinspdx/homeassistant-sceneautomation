"""Rebuild the visits, decisions, answers and watched tables from the history archive and report what they hold.

Usage: python -m lighting_data.build --archive <archive directory> --rooms <rooms.toml> --out <directory>
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from .answers import Answer, linked, read_answers
from .decisions import ADJUSTMENTS, CORRECTION, Decision, decisions
from .rooms import House, load
from .visits import CAUSES, Timeline, Visit, visits
from .watched import Watched, read_watched
from .watched import linked as linked_to_decisions

_ABSENT = {"unavailable", "unknown"}
# Entities settle within minutes of a Home Assistant start; a value that appears later is a change.
_STARTUP = dt.timedelta(minutes=10)
_LIGHTING_DOMAINS = {"light", "switch", "scene", "homeassistant"}
_TWO_STATE = ("input_boolean.", "binary_sensor.")
# Home Assistant rewrites every entity when it starts, from shortly before the start event until
# everything has reconnected.
_BEFORE_START = dt.timedelta(minutes=2)
# Flashes of one indication follow each other within a couple of seconds.
_SAME_INDICATION = dt.timedelta(seconds=5)
# A button's state is the time of its last press. A row written longer after that time than this is
# the old press being reported again, as when Home Assistant starts.
_PRESS_LAG = dt.timedelta(seconds=5)

Change = tuple[str, dt.datetime, str | None, str | None]
Window = tuple[dt.datetime, dt.datetime]


@dataclass(frozen=True)
class Call:
    """One service call that can change a light."""

    domain: str
    entities: frozenset[str]
    brightness: int | None
    colour: tuple[int, ...] | None
    tone: str | None
    account: str | None
    when: dt.datetime


def _dataset(archive: Path, table: str) -> ds.Dataset:
    return ds.dataset(archive / table, format="parquet", partitioning="hive")


def read_calls(archive: Path) -> dict[bytes, list[Call]]:
    """Every archived lighting service call, by the context id it shares with the changes it caused.

    The recorder keeps only whether a light is on, but it logs each call with its parameters, and a
    scene is logged as one call per light. The brightness and the colour a light was given are
    therefore in the call that changed it.
    """
    events = _dataset(archive, "events").to_table(
        columns=["data_id", "context_id", "context_user_id", "time_fired"],
        filter=pc.field("event_type") == "call_service",
    )
    payloads = _dataset(archive, "event_data").to_table(
        columns=["data_id", "shared_data"], filter=pc.field("data_id").isin(pc.unique(events["data_id"]))
    )
    shared = dict(zip(payloads["data_id"].to_pylist(), payloads["shared_data"].to_pylist(), strict=True))
    calls: dict[bytes, list[Call]] = defaultdict(list)
    for data_id, context, account, when in zip(*(events[name].to_pylist() for name in events.column_names), strict=True):
        # Call data too large for the recorder to store is absent.
        call = json.loads(shared.get(data_id) or "{}")
        if call.get("domain") not in _LIGHTING_DOMAINS:
            continue
        asked = call.get("service_data") or {}
        colour = asked.get("rgb_color")
        calls[context].append(
            Call(
                domain=call["domain"],
                entities=_targets(asked.get("entity_id")),
                brightness=_brightness(asked),
                colour=None if colour is None else tuple(colour),
                tone=_tone(asked),
                account=_hex(account),
                when=when,
            )
        )
    return calls


def _is_indication(made: list[Call], controllers: frozenset[str]) -> bool:
    """Whether the calls sharing a context are the controller flashing a light rather than lighting a room.

    The controller lights a room only through scenes, so a light call of its own outside one is feedback.
    """
    return bool(made) and all(call.domain == "light" and call.account in controllers for call in made)


def read_indications(house: House, calls: dict[bytes, list[Call]]) -> dict[str, list[tuple[dt.datetime, str]]]:
    """When the controller signalled what in each room, one entry per indication however often it flashed."""
    room_of = {room.indicator: room.name for room in house.rooms if room.indicator}
    flashes: dict[str, list[tuple[dt.datetime, str]]] = defaultdict(list)
    for made in calls.values():
        if not _is_indication(made, house.controller_accounts):
            continue
        for call in made:
            for entity in call.entities & room_of.keys():
                if call.colour is not None:
                    flashes[room_of[entity]].append((call.when, house.indications.get(call.colour, "other")))
    found: dict[str, list[tuple[dt.datetime, str]]] = {}
    for room, flashed in flashes.items():
        kept: list[tuple[dt.datetime, str]] = []
        latest: dict[str, dt.datetime] = {}
        for when, meaning in sorted(flashed):
            if meaning not in latest or when - latest[meaning] > _SAME_INDICATION:
                kept.append((when, meaning))
            latest[meaning] = when
        found[room] = kept
    return found


def _targets(entity_id: str | list[str] | None) -> frozenset[str]:
    if entity_id is None:
        return frozenset()
    return frozenset([entity_id] if isinstance(entity_id, str) else entity_id)


def _brightness(asked: dict) -> int | None:
    """The brightness a call asked for, on Home Assistant's 0-255 scale."""
    if asked.get("brightness") is not None:
        return int(asked["brightness"])
    if asked.get("brightness_pct") is not None:
        return round(asked["brightness_pct"] * 255 / 100)
    return None


def _tone(asked: dict) -> str | None:
    """The colour a call asked for, as a short tag: a colour temperature in kelvin, or the colour itself."""
    if asked.get("color_temp_kelvin") is not None:
        return f"{round(asked['color_temp_kelvin'])}K"
    if asked.get("color_temp") is not None:
        return f"{round(1_000_000 / asked['color_temp'])}K"
    if asked.get("hs_color") is not None:
        hue, saturation = asked["hs_color"]
        return f"hs{round(hue)},{round(saturation)}"
    if asked.get("xy_color") is not None:
        x, y = asked["xy_color"]
        return f"xy{x:.2f},{y:.2f}"
    if asked.get("rgb_color") is not None:
        return "rgb" + ",".join(str(part) for part in asked["rgb_color"])
    return None


def _hex(identifier: bytes | None) -> str | None:
    return None if identifier is None else identifier.hex()


def read_starts(archive: Path) -> list[Window]:
    """The spans in which Home Assistant was starting up, when rows are rewritten rather than changed."""
    events = _dataset(archive, "events").to_table(
        columns=["event_type", "time_fired"],
        filter=pc.field("event_type").isin(["homeassistant_stop", "homeassistant_start"]),
    ).sort_by("time_fired")
    windows: list[Window] = []
    stopped: dt.datetime | None = None
    for kind, when in zip(events["event_type"].to_pylist(), events["time_fired"].to_pylist(), strict=True):
        if kind == "homeassistant_stop":
            stopped = when
        else:
            recent_stop = stopped if stopped is not None and when - stopped <= _STARTUP else None
            windows.append((recent_stop or when - _BEFORE_START, when + _STARTUP))
            stopped = None
    return windows


def cause(calls: list[Call], account: str | None, has_parent: bool, controllers: frozenset[str]) -> str:
    """Who made a change, from the calls that share its context and the account it ran under."""
    accounts = {call.account for call in calls} | {account}
    if accounts & controllers:
        return "controller"
    if accounts - {None}:
        return "person"
    if calls or has_parent:
        return "automation"
    return "device"


def read_timeline(archive: Path, house: House, calls: dict[bytes, list[Call]], starts: list[Window]) -> Timeline:
    """Load every archived change of the entities the rooms are made of."""
    rows = (
        _dataset(archive, "states")
        .to_table(
            columns=[
                "entity_id",
                "state",
                "last_updated",
                "context_id",
                "context_user_id",
                "context_parent_id",
            ],
            filter=pc.field("entity_id").isin(sorted(house.entities())),
        )
        .sort_by("last_updated")
    )
    lights, own_controls, buttons = house.lights(), house.own_controls(), house.buttons()
    indicators = {room.indicator for room in house.rooms}
    brightness: dict[str, int] = {}
    tone: dict[str, str] = {}
    changes: list[Change] = []
    for entity, state, when, context, account, parent in zip(
        *(rows[name].to_pylist() for name in rows.column_names), strict=True
    ):
        value = None if state in _ABSENT else state
        if entity in buttons and not _pressed(value, when):
            continue
        made = calls.get(context, [])
        made_by = cause(made, _hex(account), parent is not None, house.controller_accounts)
        if entity in lights:
            if made_by == "device" and entity in own_controls:
                made_by = "wall"
            if entity in indicators and _is_indication(made, house.controller_accounts):
                made_by = "indication"
            elif value == "on":
                for call in made:
                    if entity in call.entities and call.brightness is not None:
                        brightness[entity] = call.brightness
                    if entity in call.entities and call.tone is not None:
                        tone[entity] = call.tone
                # A light switched on without a stated brightness or colour returns to the one it had.
                value += f"@{brightness[entity]}" if entity in brightness else ""
                value += f"/{tone[entity]}" if entity in tone else ""
        changes.append((entity, when, value, made_by))

    timeline = Timeline()
    if changes:
        for entity, value in _standing_values(changes, starts).items():
            timeline.add(entity, changes[0][1], value)
    for entity, when, value, made_by in changes:
        timeline.add(entity, when, value, made_by)
    return timeline


def _pressed(state: str | None, written: dt.datetime) -> bool:
    """Whether a button's row is a press happening, not an earlier press being reported again."""
    if state is None:
        return False
    try:
        pressed = dt.datetime.fromisoformat(state)
    except ValueError:
        return False
    return abs(written - pressed) <= _PRESS_LAG


def _standing_values(changes: list[Change], starts: list[Window]) -> dict[str, str]:
    """Values that already held when the archive begins, where that can be known.

    The recorder writes a row only when something changes, except that every entity is rewritten when
    Home Assistant starts. An entity first seen during a start had no change before it, so the value
    it comes up with also stands for the earlier time. An entity first seen at any other moment is
    seen changing: what it was before is the other state if it has only two, and unknown otherwise.
    """
    first_seen: dict[str, dt.datetime] = {}
    decided: set[str] = set()
    standing: dict[str, str] = {}
    for entity, when, value, _ in changes:
        seen = first_seen.setdefault(entity, when)
        if entity in decided:
            continue
        if not any(begin <= seen <= end for begin, end in starts):
            decided.add(entity)
            if entity.startswith(_TWO_STATE) and value in ("on", "off"):
                standing[entity] = "off" if value == "on" else "on"
        elif value is not None or when - seen > _STARTUP:
            decided.add(entity)
            if value is not None and when - seen <= _STARTUP:
                standing[entity] = value
    return standing


def _when(house: House, moments: list[dt.datetime]) -> dict[str, pa.Array]:
    local = [moment.astimezone(house.timezone) for moment in moments]
    return {
        "local_hour": pa.array([t.hour + t.minute / 60 for t in local], pa.float64()),
        "weekday": pa.array([t.weekday() for t in local], pa.int8()),
    }


def _context(house: House, contexts: list[dict[str, str | None]]) -> dict[str, pa.Array]:
    names = sorted({name for room in house.rooms for name in room.context})
    return {f"context_{name}": pa.array([context.get(name) for context in contexts], pa.string()) for name in names}


def _sun(positions: list[tuple[float, float] | None]) -> dict[str, pa.Array]:
    return {
        "sun_elevation": pa.array([sun[0] if sun else None for sun in positions], pa.float64()),
        "sun_azimuth": pa.array([sun[1] if sun else None for sun in positions], pa.float64()),
    }


def to_table(house: House, found: list[Visit]) -> pa.Table:
    columns = {
        "room": pa.array([v.room for v in found], pa.string()),
        "layout": pa.array([v.layout for v in found], pa.int16()),
        "start": pa.array([v.start for v in found], pa.timestamp("us", tz="UTC")),
        "end": pa.array([v.end for v in found], pa.timestamp("us", tz="UTC")),
        "duration_s": pa.array([(v.end - v.start).total_seconds() for v in found], pa.float64()),
        **_when(house, [v.start for v in found]),
        "stopped": pa.array([v.stopped for v in found], pa.bool_()),
        "nobody_home": pa.array([v.nobody_home for v in found], pa.bool_()),
        "seen_by": pa.array(["+".join(v.seen_by) for v in found], pa.string()),
        "exit_look": pa.array([v.exit_look for v in found], pa.string()),
        **_sun([v.sun for v in found]),
    }
    for made_by in CAUSES:
        columns[f"changes_by_{made_by}"] = pa.array([v.changes_by.get(made_by, 0) for v in found], pa.int32())
    for meaning in sorted({*house.indications.values(), *(m for v in found for m in v.indications)}):
        columns[f"indications_{meaning}"] = pa.array([v.indications.get(meaning, 0) for v in found], pa.int32())
    return pa.table(columns | _context(house, [v.context for v in found]))


def decisions_table(house: House, made: list[Decision]) -> pa.Table:
    columns = {
        "room": pa.array([d.room for d in made], pa.string()),
        "layout": pa.array([d.layout for d in made], pa.int16()),
        "stay": pa.array([d.stay for d in made], pa.timestamp("us", tz="UTC")),
        "moment": pa.array([d.moment for d in made], pa.timestamp("us", tz="UTC")),
        "into_stay_s": pa.array([(d.moment - d.stay).total_seconds() for d in made], pa.float64()),
        **_when(house, [d.moment for d in made]),
        "kinds": pa.array(["+".join(d.kinds) for d in made], pa.string()),
        "changed": pa.array([";".join(f"{name}={value}" for name, value in d.changed.items()) for d in made], pa.string()),
        "chosen_by": pa.array([d.chosen_by for d in made], pa.string()),
        "before_look": pa.array([d.before_look for d in made], pa.string()),
        "before_level": pa.array([d.before_level for d in made], pa.int8()),
        "look": pa.array([d.look for d in made], pa.string()),
        "level": pa.array([d.level for d in made], pa.int8()),
        "stood_s": pa.array([d.stood.total_seconds() for d in made], pa.float64()),
        "ended_by": pa.array([d.ended_by for d in made], pa.string()),
        "wanted_look": pa.array([d.wanted_look for d in made], pa.string()),
        "wanted_level": pa.array([d.wanted_level for d in made], pa.int8()),
        "corrected": pa.array([d.corrected for d in made], pa.bool_()),
        "leaving": pa.array([d.leaving for d in made], pa.bool_()),
        "dropped_out": pa.array([d.dropped_out for d in made], pa.bool_()),
        "nobody_home": pa.array([d.nobody_home for d in made], pa.bool_()),
        "deliberate": pa.array([d.deliberate for d in made], pa.bool_()),
        **_sun([d.sun for d in made]),
    }
    return pa.table(columns | _context(house, [d.context for d in made]))


def answers_table(answers: list[Answer]) -> pa.Table:
    return pa.table(
        {
            "asked_at": pa.array([a.asked_at for a in answers], pa.timestamp("us", tz="UTC")),
            "question": pa.array([a.question for a in answers], pa.string()),
            "experiment": pa.array([a.experiment for a in answers], pa.string()),
            "room": pa.array([a.room for a in answers], pa.string()),
            "message": pa.array([a.message for a in answers], pa.string()),
            "outcome": pa.array([a.outcome for a in answers], pa.string()),
            "answer": pa.array([a.answer for a in answers], pa.string()),
            "answered_at": pa.array([a.answered_at for a in answers], pa.timestamp("us", tz="UTC")),
            "first_outcome": pa.array([a.first_outcome for a in answers], pa.string()),
            "decision": pa.array([a.decision for a in answers], pa.timestamp("us", tz="UTC")),
        }
    )


def watched_table(watched: list[Watched]) -> pa.Table:
    return pa.table(
        {
            "moment": pa.array([w.moment for w in watched], pa.timestamp("us", tz="UTC")),
            "room": pa.array([w.room for w in watched], pa.string()),
            "slot": pa.array([w.slot for w in watched], pa.string()),
            "look": pa.array([json.dumps(w.look, sort_keys=True) for w in watched], pa.string()),
            "policy_look": pa.array([w.policy_look for w in watched], pa.int16()),
            "would_choose": pa.array([w.would_choose and json.dumps(w.would_choose, sort_keys=True) for w in watched], pa.string()),
            "agrees": pa.array([w.agrees for w in watched], pa.bool_()),
            "decision": pa.array([w.decision for w in watched], pa.timestamp("us", tz="UTC")),
            "corrected": pa.array([w.corrected for w in watched], pa.bool_()),
        }
    )


def report(found: list[Visit], made: list[Decision], answers: list[Answer] = (), watched: list[Watched] = ()) -> str:
    """Per room: who or what the stays were, and how the lighting chosen at each decision fared."""
    lines = []
    by_room: dict[str, list[Visit]] = defaultdict(list)
    for visit in found:
        by_room[visit.room].append(visit)
    for room, all_visits in by_room.items():
        empty = [v for v in all_visits if v.nobody_home]
        lines.append(
            f"{room}: {len(all_visits)} visits, {sum(v.stopped for v in all_visits)} with the controller stopped "
            f"on arrival, {len(empty)} while nobody was home"
        )
        for title, group in (("seen by", [v for v in all_visits if not v.nobody_home]), ("seen by, nobody home", empty)):
            seen = Counter("+".join(v.seen_by) or "no sensor named" for v in group)
            if any(v.seen_by for v in group):
                lines.append(f"   {title}: " + ", ".join(f"{names} {count}" for names, count in seen.most_common()))
        touched = {made_by: sum(bool(v.changes_by.get(made_by)) for v in all_visits) for made_by in ("person", "wall", "device")}
        lines.append(
            f"   visits with a light changed through Home Assistant by a person: {touched['person']}, "
            f"at its wall control: {touched['wall']}, at a fallback switch: {touched['device']}"
        )
        signalled = sum((Counter(v.indications) for v in all_visits), Counter())
        if signalled:
            lines.append("   indications: " + ", ".join(f"{meaning} {count}" for meaning, count in signalled.most_common()))
        own = [d for d in made if d.room == room and not d.nobody_home]
        arrivals = [d for d in own if d.kinds == ("arrival",)]
        chosen = [d for d in arrivals if d.level is not None]
        lines.append(
            f"   arrivals met with a choice: {len(arrivals)}, of which the controller applied a level in {len(chosen)}; "
            f"corrected within {CORRECTION.total_seconds() / 60:.0f} minutes: {sum(d.corrected for d in chosen)}"
        )
        later = Counter("+".join(d.kinds) for d in own if d.kinds != ("arrival",))
        if later:
            lines.append("   later decisions: " + ", ".join(f"{kinds} {count}" for kinds, count in later.most_common()))
        cut_short = Counter(d.ended_by for d in own if d.ended_by in ("controller", "automation"))
        lines.append(
            f"   choices ended by the controller changing the lighting by itself: {cut_short['controller']}, "
            f"by another automation: {cut_short['automation']}"
        )
        adjusted = sum(bool(ADJUSTMENTS & set(d.kinds)) for d in own)
        lines.append(
            f"   adjustments by an occupant: {adjusted}, of which dimming on the way out: {sum(d.leaving for d in own)}; "
            f"decisions with a light they asked for out of reach: {sum(d.dropped_out for d in own)}"
        )
    by_question: dict[str, Counter] = defaultdict(Counter)
    for answer in answers:
        by_question[answer.question][answer.outcome] += 1
    for question, outcomes in sorted(by_question.items()):
        lines.append(f"asked on the phone, {question}: " + ", ".join(f"{outcome} {count}" for outcome, count in outcomes.most_common()))
    by_watched_room: dict[str, list[Watched]] = defaultdict(list)
    for arrival in watched:
        by_watched_room[arrival.room].append(arrival)
    for room, arrivals in sorted(by_watched_room.items()):
        same = [a for a in arrivals if a.agrees]
        other = [a for a in arrivals if a.agrees is False]
        lines.append(
            f"watched by the integration, {room}: {len(arrivals)} arrivals; the room showed the policy's look in {len(same)} "
            f"(an occupant then changed {sum(bool(a.corrected) for a in same)}), something else in {len(other)} "
            f"(changed {sum(bool(a.corrected) for a in other)}), no comparison in {len(arrivals) - len(same) - len(other)}"
        )
    return "\n".join(lines)


def _write(table: pa.Table, path: Path) -> None:
    # Written beside the target and moved into place, so a reader never opens a half-written table.
    incoming = path.with_name(path.name + ".incoming")
    pq.write_table(table, incoming, compression="zstd")
    os.replace(incoming, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--archive", type=Path, required=True, help="directory that holds the history archive")
    parser.add_argument("--rooms", type=Path, required=True, help="TOML file that defines the rooms")
    parser.add_argument("--out", type=Path, required=True, help="directory to write the tables to")
    args = parser.parse_args(argv)

    house = load(args.rooms)
    calls = read_calls(args.archive)
    timeline = read_timeline(args.archive, house, calls, read_starts(args.archive))
    found = sorted(visits(house, timeline, read_indications(house, calls)), key=lambda visit: visit.start)
    made = sorted(decisions(house, timeline, found), key=lambda decision: decision.moment)
    answers = linked(read_answers(args.archive), made)
    watched = linked_to_decisions(read_watched(args.archive), made)
    args.out.mkdir(parents=True, exist_ok=True)
    _write(to_table(house, found), args.out / "visits.parquet")
    _write(decisions_table(house, made), args.out / "decisions.parquet")
    _write(answers_table(answers), args.out / "answers.parquet")
    _write(watched_table(watched), args.out / "watched.parquet")
    print(report(found, made, answers, watched))
    print(f"{len(found)} visits, {len(made)} decisions, {len(answers)} answers and {len(watched)} watched arrivals written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
