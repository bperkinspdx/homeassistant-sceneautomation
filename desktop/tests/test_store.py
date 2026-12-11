import datetime as dt

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
import pytest

from ha_history.store import Archive, last_complete_day, pending_days

DAY = dt.date(2026, 12, 1)


def at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).replace(tzinfo=dt.UTC)


def test_a_day_is_complete_only_after_the_settle_period():
    assert last_complete_day(at("2026-12-02 00:09:59")) == dt.date(2026, 11, 30)
    assert last_complete_day(at("2026-12-02 00:10:00")) == dt.date(2026, 12, 1)


def test_completeness_is_judged_in_utc():
    pacific_evening = dt.datetime(2026, 12, 1, 16, 30, tzinfo=dt.timezone(dt.timedelta(hours=-8)))
    assert last_complete_day(pacific_evening) == dt.date(2026, 12, 1)


def test_pending_days_are_the_gaps_oldest_first():
    archived = {dt.date(2026, 12, 2)}
    assert pending_days(DAY, dt.date(2026, 12, 4), archived) == [
        dt.date(2026, 12, 1),
        dt.date(2026, 12, 3),
        dt.date(2026, 12, 4),
    ]


def test_nothing_is_pending_before_the_first_day_is_complete():
    assert pending_days(DAY, dt.date(2026, 11, 30), set()) == []


def sample_tables() -> dict[str, pa.Table]:
    stamp = pa.timestamp("us", tz="UTC")
    return {
        "states": pa.table(
            {
                "state_id": pa.array([1, 2, 3], pa.int64()),
                "entity_id": pa.array(["light.a", "light.a", "sensor.b"]),
                "last_updated": pa.array([1_000_000, 2_000_000, 3_000_000], stamp),
                "context_id": pa.array([b"\x01" * 16, b"\x02" * 16, None], pa.binary()),
            }
        ),
        "state_attributes": pa.table(
            {"attributes_id": pa.array([7], pa.int64()), "shared_attrs": pa.array(['{"a": 1}'])}
        ),
    }


def folders(directory) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


def test_a_published_day_reads_back_unchanged(tmp_path):
    archive = Archive(tmp_path)
    tables = sample_tables()

    size = archive.publish(DAY, tables, completes="states")

    files = [archive.day_dir(name, DAY) / f"{name}.parquet" for name in tables]
    assert size == sum(path.stat().st_size for path in files)
    for path, table in zip(files, tables.values(), strict=True):
        assert pq.read_table(path).equals(table)


def test_each_table_directory_reads_as_one_dataset(tmp_path):
    archive = Archive(tmp_path)
    archive.publish(DAY, sample_tables(), completes="states")
    archive.publish(DAY + dt.timedelta(days=1), sample_tables(), completes="states")

    states = ds.dataset(tmp_path / "states", format="parquet", partitioning="hive").to_table()

    assert states.num_rows == 6
    assert set(states["date"].to_pylist()) == {"2026-12-01", "2026-12-02"}


def test_only_published_days_count_as_archived(tmp_path):
    archive = Archive(tmp_path)
    archive.publish(DAY, sample_tables(), completes="states")
    (tmp_path / "states" / ".incoming-2026-12-02-123").mkdir()

    assert archive.archived_days("states") == {DAY}
    assert archive.archived_days("events") == set()


def test_a_day_cannot_be_published_twice(tmp_path):
    archive = Archive(tmp_path)
    archive.publish(DAY, sample_tables(), completes="states")
    replacement = {name: table.slice(0, 0) for name, table in sample_tables().items()}

    with pytest.raises(FileExistsError):
        archive.publish(DAY, replacement, completes="states")

    assert pq.read_table(archive.day_dir("states", DAY) / "states.parquet").num_rows == 3
    assert pq.read_table(archive.day_dir("state_attributes", DAY) / "state_attributes.parquet").num_rows == 1
    assert folders(tmp_path / "states") == folders(tmp_path / "state_attributes") == ["date=2026-12-01"]


def test_leftovers_of_an_interrupted_run_are_replaced(tmp_path):
    archive = Archive(tmp_path)
    stale = archive.day_dir("state_attributes", DAY)
    stale.mkdir(parents=True)
    (stale / "half-written.parquet").write_bytes(b"")

    archive.publish(DAY, sample_tables(), completes="states")

    assert folders(stale) == ["state_attributes.parquet"]
    assert archive.archived_days("states") == {DAY}
