import json

import pyarrow.parquet as pq
import pytest

from lighting_replay.daily import main, run
from test_build import ROOMS_TOML, archive_with_one_visit


def test_a_daily_run_leaves_the_tables_a_policy_and_a_dated_report(tmp_path):
    rooms = tmp_path / "rooms.toml"
    rooms.write_text(ROOMS_TOML, encoding="utf-8")
    archive = archive_with_one_visit(tmp_path)
    out = tmp_path / "tables"

    report = run(archive.root, rooms, out)

    assert report == out / "reports" / "2026-12-01.txt"
    text = report.read_text(encoding="utf-8")
    assert "den: 1 visits" in text and "den (layout 1)" in text and "All scored arrivals" in text
    assert pq.read_table(out / "decisions.parquet").num_rows == 3
    assert pq.read_table(out / "visits.parquet").num_rows == 1
    assert pq.read_table(out / "answers.parquet").num_rows == 0
    assert pq.read_table(out / "watched.parquet").num_rows == 0
    assert json.loads((out / "policy.json").read_text(encoding="utf-8"))["rooms"]["den"]["layout"] == 1


def test_a_run_that_fails_leaves_what_went_wrong_beside_the_reports_until_one_succeeds(tmp_path):
    rooms = tmp_path / "rooms.toml"
    rooms.write_text(ROOMS_TOML, encoding="utf-8")
    out = tmp_path / "tables"
    arguments = ["--rooms", str(rooms), "--out", str(out)]

    with pytest.raises(Exception):
        main(["--archive", str(tmp_path / "missing"), *arguments])

    failure = out / "reports" / "failure.txt"
    assert "Traceback" in failure.read_text(encoding="utf-8")

    assert main(["--archive", str(archive_with_one_visit(tmp_path).root), *arguments]) == 0
    assert not failure.exists()
