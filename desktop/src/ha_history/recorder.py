"""Reads of the Home Assistant recorder database, shaped as Arrow tables."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass

import psycopg
import pyarrow as pa
import pyarrow.compute as pc

_TIMESTAMP = pa.timestamp("us", tz="UTC")
_HOUR = 3600
_PAYLOAD_BATCH = 5000


@dataclass(frozen=True)
class _Dataset:
    """How one recorder table, and the JSON payloads its rows point to, is read."""

    table: str
    clock: str
    select: str
    schema: pa.Schema
    order: tuple[str, ...]
    payload_name: str
    payload_key: str
    payload_select: str
    payload_schema: pa.Schema


# The recorder stores times as epoch seconds in a double. Converting to whole microseconds in the
# query keeps the full precision and lets Arrow read them as timestamps without a float round trip.
_DATASETS = {
    "states": _Dataset(
        table="states",
        clock="last_updated_ts",
        select="""
            select s.state_id, m.entity_id, s.state, s.attributes_id,
                   (s.last_updated_ts * 1000000)::bigint,
                   (s.last_changed_ts * 1000000)::bigint,
                   (s.last_reported_ts * 1000000)::bigint,
                   s.old_state_id, s.origin_idx,
                   s.context_id_bin, s.context_user_id_bin, s.context_parent_id_bin
            from states s left join states_meta m on m.metadata_id = s.metadata_id
            where s.last_updated_ts >= %s and s.last_updated_ts < %s
        """,
        schema=pa.schema(
            [
                ("state_id", pa.int64()),
                ("entity_id", pa.string()),
                ("state", pa.string()),
                ("attributes_id", pa.int64()),
                ("last_updated", _TIMESTAMP),
                ("last_changed", _TIMESTAMP),
                ("last_reported", _TIMESTAMP),
                ("old_state_id", pa.int64()),
                ("origin_idx", pa.int16()),
                ("context_id", pa.binary()),
                ("context_user_id", pa.binary()),
                ("context_parent_id", pa.binary()),
            ]
        ),
        order=("entity_id", "last_updated", "state_id"),
        payload_name="state_attributes",
        payload_key="attributes_id",
        payload_select="select attributes_id, hash, shared_attrs from state_attributes where attributes_id = any(%s)",
        payload_schema=pa.schema([("attributes_id", pa.int64()), ("hash", pa.int64()), ("shared_attrs", pa.string())]),
    ),
    "events": _Dataset(
        table="events",
        clock="time_fired_ts",
        select="""
            select e.event_id, t.event_type, e.data_id,
                   (e.time_fired_ts * 1000000)::bigint,
                   e.origin_idx,
                   e.context_id_bin, e.context_user_id_bin, e.context_parent_id_bin
            from events e left join event_types t on t.event_type_id = e.event_type_id
            where e.time_fired_ts >= %s and e.time_fired_ts < %s
        """,
        schema=pa.schema(
            [
                ("event_id", pa.int64()),
                ("event_type", pa.string()),
                ("data_id", pa.int64()),
                ("time_fired", _TIMESTAMP),
                ("origin_idx", pa.int16()),
                ("context_id", pa.binary()),
                ("context_user_id", pa.binary()),
                ("context_parent_id", pa.binary()),
            ]
        ),
        order=("event_type", "time_fired", "event_id"),
        payload_name="event_data",
        payload_key="data_id",
        payload_select="select data_id, hash, shared_data from event_data where data_id = any(%s)",
        payload_schema=pa.schema([("data_id", pa.int64()), ("hash", pa.int64()), ("shared_data", pa.string())]),
    ),
}


def table_from_rows(schema: pa.Schema, rows: Sequence[tuple]) -> pa.Table:
    """Build a table from query rows whose columns are in the schema's order."""
    if not rows:
        return schema.empty_table()
    columns = zip(*rows, strict=True)
    return pa.Table.from_arrays(
        [pa.array(column, type=field.type) for column, field in zip(columns, schema, strict=True)],
        schema=schema,
    )


def _day_start(day: dt.date) -> float:
    return dt.datetime(day.year, day.month, day.day, tzinfo=dt.UTC).timestamp()


class Recorder:
    """The recorder database as a source of whole UTC days."""

    datasets = tuple(_DATASETS)

    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    @classmethod
    def connect(cls, url: str) -> Recorder:
        # Autocommit keeps every query in its own short transaction, so a long pull never holds a
        # snapshot open and blocks the database's cleanup of the rows Home Assistant is deleting.
        return cls(psycopg.connect(url, autocommit=True, connect_timeout=15))

    def close(self) -> None:
        self._connection.close()

    def first_day(self, dataset: str) -> dt.date | None:
        spec = _DATASETS[dataset]
        (oldest,) = self._connection.execute(f"select min({spec.clock}) from {spec.table}").fetchone()
        return None if oldest is None else dt.datetime.fromtimestamp(oldest, dt.UTC).date()

    def count(self, dataset: str, day: dt.date) -> int:
        spec = _DATASETS[dataset]
        start = _day_start(day)
        (rows,) = self._connection.execute(
            f"select count(*) from {spec.table} where {spec.clock} >= %s and {spec.clock} < %s",
            (start, start + 24 * _HOUR),
        ).fetchone()
        return rows

    def read(self, dataset: str, day: dt.date) -> dict[str, pa.Table]:
        """A day's rows and the payloads they reference, keyed by the recorder table each comes from."""
        spec = _DATASETS[dataset]
        start = _day_start(day)
        # One hour per query keeps each statement far below the read-only role's time limit and the
        # rows held as Python objects to a small fraction of the day.
        hours = [
            table_from_rows(
                spec.schema,
                self._connection.execute(spec.select, (start + n * _HOUR, start + (n + 1) * _HOUR)).fetchall(),
            )
            for n in range(24)
        ]
        rows = pa.concat_tables(hours).sort_by([(column, "ascending") for column in spec.order])

        payload_ids = pc.unique(rows[spec.payload_key].drop_null()).to_pylist()
        payload_rows: list[tuple] = []
        for offset in range(0, len(payload_ids), _PAYLOAD_BATCH):
            batch = payload_ids[offset : offset + _PAYLOAD_BATCH]
            payload_rows.extend(self._connection.execute(spec.payload_select, (batch,)).fetchall())
        payloads = table_from_rows(spec.payload_schema, payload_rows).sort_by(spec.payload_key)

        return {dataset: rows, spec.payload_name: payloads}
