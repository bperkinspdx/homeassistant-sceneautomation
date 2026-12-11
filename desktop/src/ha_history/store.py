"""The archive on disk: one dataset directory per table, holding one immutable folder per UTC day."""

from __future__ import annotations

import datetime as dt
import os
import shutil
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

# A day is only archived once the recorder has had time to commit its last rows.
SETTLE = dt.timedelta(minutes=10)

_DAY_PREFIX = "date="
_INCOMING_PREFIX = ".incoming-"


def last_complete_day(now: dt.datetime) -> dt.date:
    """The most recent UTC day whose rows can no longer change."""
    return (now.astimezone(dt.UTC) - SETTLE).date() - dt.timedelta(days=1)


def pending_days(first: dt.date, last: dt.date, archived: set[dt.date]) -> list[dt.date]:
    """Days from first to last, inclusive, that are not in the archive yet, oldest first."""
    count = (last - first).days + 1
    return [day for day in (first + dt.timedelta(days=n) for n in range(count)) if day not in archived]


class Archive:
    def __init__(self, root: Path) -> None:
        self.root = root

    def day_dir(self, table: str, day: dt.date) -> Path:
        return self.root / table / f"{_DAY_PREFIX}{day.isoformat()}"

    def archived_days(self, table: str) -> set[dt.date]:
        directory = self.root / table
        if not directory.is_dir():
            return set()
        return {
            dt.date.fromisoformat(entry.name.removeprefix(_DAY_PREFIX))
            for entry in directory.iterdir()
            if entry.is_dir() and entry.name.startswith(_DAY_PREFIX)
        }

    def publish(self, day: dt.date, tables: dict[str, pa.Table], *, completes: str) -> int:
        """Store a day's tables, each in its own dataset directory. Returns the bytes written.

        `completes` names the table whose presence marks the day as archived. Every table is written
        to a private folder first and renamed into place, that table last, so a reader never sees a
        half-written file and an interrupted run leaves the day pending rather than partly archived.
        """
        if self.day_dir(completes, day).exists():
            raise FileExistsError(f"{completes} {day} is already archived")
        incoming = {
            name: self.day_dir(name, day).with_name(f"{_INCOMING_PREFIX}{day.isoformat()}-{os.getpid()}")
            for name in tables
        }
        try:
            size = 0
            for name, table in tables.items():
                incoming[name].mkdir(parents=True)
                path = incoming[name] / f"{name}.parquet"
                _write_parquet(table, path)
                size += path.stat().st_size
            for name in sorted(tables, key=lambda name: name == completes):
                final = self.day_dir(name, day)
                if name != completes:
                    # A folder already here belongs to a run that stopped before the day was complete.
                    shutil.rmtree(final, ignore_errors=True)
                os.rename(incoming[name], final)
        except BaseException:
            for folder in incoming.values():
                shutil.rmtree(folder, ignore_errors=True)
            raise
        return size


def _write_parquet(table: pa.Table, path: Path) -> None:
    """Write with the encodings that suit recorder data.

    Repeated text (entity ids, states, event types) is dictionary-encoded; ids and timestamps, which
    climb steadily once a day is sorted by entity, are delta-encoded.
    """
    text = [f.name for f in table.schema if pa.types.is_string(f.type) and not f.name.startswith("shared_")]
    steady = [f.name for f in table.schema if pa.types.is_integer(f.type) or pa.types.is_timestamp(f.type)]
    pq.write_table(
        table,
        path,
        compression="zstd",
        compression_level=12,
        use_dictionary=text,
        column_encoding={name: "DELTA_BINARY_PACKED" for name in steady},
    )
