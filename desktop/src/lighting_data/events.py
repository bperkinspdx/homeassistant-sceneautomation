"""Events from the history archive, each with the data it carried."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.dataset as ds


def read_events(archive: Path, kinds: Iterable[str]) -> list[tuple[str, dt.datetime, dict]]:
    """Every archived event of the kinds asked for, with its data, in time order."""
    events = ds.dataset(archive / "events", format="parquet", partitioning="hive").to_table(
        columns=["event_type", "time_fired", "data_id"], filter=pc.field("event_type").isin(list(kinds))
    )
    payloads = ds.dataset(archive / "event_data", format="parquet", partitioning="hive").to_table(
        columns=["data_id", "shared_data"], filter=pc.field("data_id").isin(pc.unique(events["data_id"]))
    )
    shared = dict(zip(payloads["data_id"].to_pylist(), payloads["shared_data"].to_pylist(), strict=True))
    found = [
        # Event data too large for the recorder to store is absent.
        (kind, when, json.loads(shared.get(data_id) or "{}"))
        for kind, when, data_id in zip(*(events[name].to_pylist() for name in events.column_names), strict=True)
    ]
    return sorted(found, key=lambda event: event[1])
