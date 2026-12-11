import json

import pyarrow.parquet as pq

from lighting_replay.daily import run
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
    assert json.loads((out / "policy.json").read_text(encoding="utf-8"))["rooms"]["den"]["layout"] == 1
