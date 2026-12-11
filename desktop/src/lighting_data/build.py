"""Rebuild the visits table from the history archive and report how the current controller does.

Usage: python -m lighting_data.build --archive <archive directory> --rooms <rooms.toml> --out <visits.parquet>
"""

from __future__ import annotations

import argparse
import datetime as dt
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from .rooms import House, load
from .visits import Timeline, Visit, visits

_ABSENT = {"unavailable", "unknown"}
# Entities settle within minutes of a Home Assistant start; a value that appears later is a change.
_STARTUP = dt.timedelta(minutes=10)


def read_timeline(archive: Path, house: House) -> Timeline:
    """Load every archived change of the entities the rooms are made of."""
    rows = (
        ds.dataset(archive / "states", format="parquet", partitioning="hive")
        .to_table(
            columns=["entity_id", "state", "old_state_id", "last_updated"],
            filter=pc.field("entity_id").isin(sorted(house.entities())),
        )
        .sort_by("last_updated")
    )
    changes = [
        (entity, when, None if state in _ABSENT else state, old_state_id is None)
        for entity, state, old_state_id, when in zip(*(rows[name].to_pylist() for name in rows.column_names), strict=True)
    ]
    timeline = Timeline()
    if changes:
        for entity, value in _standing_values(changes).items():
            timeline.add(entity, changes[0][1], value)
    for entity, when, value, _ in changes:
        timeline.add(entity, when, value)
    return timeline


def _standing_values(changes: list[tuple[str, dt.datetime, str | None, bool]]) -> dict[str, str]:
    """Values that already held when the archive begins.

    The recorder writes a row only when something changes, and links each row to the one before it
    except for the first of a Home Assistant run. An entity whose first archived row is such a first
    row had no change since the archive began, so the value it starts the run with is also its value
    for all the time before.
    """
    first_seen: dict[str, tuple[dt.datetime, bool]] = {}
    standing: dict[str, str] = {}
    for entity, when, value, opens_run in changes:
        seen, opened_run = first_seen.setdefault(entity, (when, opens_run))
        if opened_run and value is not None and entity not in standing and when - seen <= _STARTUP:
            standing[entity] = value
    return standing


def to_table(house: House, found: list[Visit]) -> pa.Table:
    context = sorted({name for room in house.rooms for name in room.context})
    local = [visit.start.astimezone(house.timezone) for visit in found]
    columns = {
        "room": pa.array([v.room for v in found], pa.string()),
        "layout": pa.array([v.layout for v in found], pa.int16()),
        "start": pa.array([v.start for v in found], pa.timestamp("us", tz="UTC")),
        "end": pa.array([v.end for v in found], pa.timestamp("us", tz="UTC")),
        "duration_s": pa.array([(v.end - v.start).total_seconds() for v in found], pa.float64()),
        "local_hour": pa.array([t.hour + t.minute / 60 for t in local], pa.float64()),
        "weekday": pa.array([t.weekday() for t in local], pa.int8()),
        "entry_level": pa.array([v.entry_level for v in found], pa.int8()),
        "settled_level": pa.array([v.settled_level for v in found], pa.int8()),
        "entry_look": pa.array([v.entry_look for v in found], pa.string()),
        "settled_look": pa.array([v.settled_look for v in found], pa.string()),
        "exit_look": pa.array([v.exit_look for v in found], pa.string()),
        "look_changes": pa.array([v.look_changes for v in found], pa.int32()),
        "corrected": pa.array([v.corrected for v in found], pa.bool_()),
    }
    for name in context:
        columns[f"context_{name}"] = pa.array([v.context.get(name) for v in found], pa.string())
    return pa.table(columns)


def report(found: list[Visit]) -> str:
    """How often the controller's choice stood, next to the best any clock-only rule could do.

    Only visits where the controller applied a level on arrival are scored. The clock-only ceiling
    picks, with hindsight, the single best look and level for each room and time of day, so what it
    still gets wrong can only be fixed by context beyond the clock.
    """
    lines = []
    by_room: dict[str, list[Visit]] = defaultdict(list)
    for visit in found:
        by_room[visit.room].append(visit)
    for room, all_visits in by_room.items():
        acted = [v for v in all_visits if v.entry_level is not None]
        lines.append(f"{room}: {len(all_visits)} visits, {len(acted)} with a controller choice")
        if not acted:
            continue
        kept = sum(not v.corrected for v in acted)
        groups: dict[tuple, Counter] = defaultdict(Counter)
        for v in acted:
            groups[(v.layout, v.context.get("time_of_day"))][(v.settled_look, v.settled_level)] += 1
        ceiling = sum(counts.most_common(1)[0][1] for counts in groups.values())
        lines.append(
            f"   choice kept: {100 * kept / len(acted):.0f}%   clock-only ceiling: {100 * ceiling / len(acted):.0f}%"
        )
        by_time: dict[str | None, list[Visit]] = defaultdict(list)
        for v in acted:
            by_time[v.context.get("time_of_day")].append(v)
        for time_of_day, group in sorted(by_time.items(), key=lambda item: -len(item[1])):
            changed = sum(v.corrected for v in group)
            lines.append(f"   {time_of_day or 'unknown':<14} {len(group):>4} visits, {100 * changed / len(group):3.0f}% changed")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--archive", type=Path, required=True, help="directory that holds the history archive")
    parser.add_argument("--rooms", type=Path, required=True, help="TOML file that defines the rooms")
    parser.add_argument("--out", type=Path, required=True, help="Parquet file to write the visits to")
    args = parser.parse_args(argv)

    house = load(args.rooms)
    found = sorted(visits(house, read_timeline(args.archive, house)), key=lambda visit: visit.start)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(to_table(house, found), args.out, compression="zstd")
    print(report(found))
    print(f"{len(found)} visits written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
