import datetime as dt
import http.server
import json
import threading

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ha_history.archive import IncompleteDay, archive_pending, report_progress
from ha_history.recorder import table_from_rows
from ha_history.store import Archive

NOW = dt.datetime(2026, 12, 4, 6, 0, tzinfo=dt.UTC)


class FakeSource:
    """Three days of states, the last still in progress, and no events at all."""

    datasets = ("states", "events")

    def __init__(self, miscount: int = 0) -> None:
        self.miscount = miscount
        self.reads: list[dt.date] = []

    def first_day(self, dataset):
        return dt.date(2026, 12, 2) if dataset == "states" else None

    def count(self, dataset, day):
        return day.day + self.miscount

    def read(self, dataset, day):
        self.reads.append(day)
        return {"states": pa.table({"state_id": pa.array(range(day.day), pa.int64())})}


def test_each_complete_day_is_archived_once(tmp_path):
    source = FakeSource()
    archive = Archive(tmp_path)

    assert archive_pending(source, archive, NOW) == 2
    assert archive_pending(source, archive, NOW) == 0

    assert source.reads == [dt.date(2026, 12, 2), dt.date(2026, 12, 3)]
    assert archive.archived_days("states") == {dt.date(2026, 12, 2), dt.date(2026, 12, 3)}
    assert pq.read_table(archive.day_dir("states", dt.date(2026, 12, 3)) / "states.parquet").num_rows == 3


def test_a_day_that_does_not_match_the_source_is_not_published(tmp_path):
    archive = Archive(tmp_path)

    with pytest.raises(IncompleteDay):
        archive_pending(FakeSource(miscount=1), archive, NOW)

    assert archive.archived_days("states") == set()


def test_rows_become_typed_columns():
    schema = pa.schema(
        [
            ("state_id", pa.int64()),
            ("entity_id", pa.string()),
            ("last_changed", pa.timestamp("us", tz="UTC")),
            ("context_id", pa.binary()),
        ]
    )
    rows = [(1, "light.a", 1_765_000_000_250_000, b"\x01" * 16), (2, None, None, None)]

    table = table_from_rows(schema, rows)

    assert table.schema == schema
    assert table["last_changed"][0].as_py() == dt.datetime(2025, 12, 6, 5, 46, 40, 250_000, tzinfo=dt.UTC)
    assert table["entity_id"].null_count == table["last_changed"].null_count == table["context_id"].null_count == 1


def test_no_rows_still_give_the_full_schema():
    schema = pa.schema([("state_id", pa.int64()), ("entity_id", pa.string())])

    assert table_from_rows(schema, []).equals(schema.empty_table())


def test_progress_is_reported_as_a_date_on_a_home_assistant_entity():
    received = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            received["path"] = self.path
            received["authorization"] = self.headers["Authorization"]
            received["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()

    report_progress(f"http://127.0.0.1:{server.server_port}/", "secret", "input_datetime.last_day", dt.date(2026, 12, 3))
    server.server_close()

    assert received == {
        "path": "/api/services/input_datetime/set_datetime",
        "authorization": "Bearer secret",
        "body": {"entity_id": "input_datetime.last_day", "date": "2026-12-03"},
    }
