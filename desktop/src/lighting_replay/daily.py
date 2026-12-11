"""Rebuild the tables, the policy and the scores from the archive and keep what they print as a report.

Meant to run once a day after the archive has taken in the day before, so that each morning the
tables hold yesterday and there is a dated record of what they showed.

Usage: python -m lighting_replay.daily --archive <archive directory> --rooms <rooms.toml> --out <directory>
"""

from __future__ import annotations

import argparse
import contextlib
import io
import traceback
from pathlib import Path

from ha_history.store import Archive
from lighting_data import build

from . import policy, replay


def run(archive: Path, rooms: Path, out: Path) -> Path:
    """Run every step into `out` and return the report, named after the last day the archive holds."""
    printed = io.StringIO()
    decisions = out / "decisions.parquet"
    with contextlib.redirect_stdout(printed):
        build.main(["--archive", str(archive), "--rooms", str(rooms), "--out", str(out)])
        print()
        policy.main(["--decisions", str(decisions), "--rooms", str(rooms), "--out", str(out / "policy.json")])
        print()
        replay.main(["--decisions", str(decisions)])
    last_day = max(Archive(archive).archived_days("states"))
    report = out / "reports" / f"{last_day.isoformat()}.txt"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(printed.getvalue(), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--archive", type=Path, required=True, help="directory that holds the history archive")
    parser.add_argument("--rooms", type=Path, required=True, help="TOML file that defines the rooms")
    parser.add_argument("--out", type=Path, required=True, help="directory for the tables, the policy and the reports")
    args = parser.parse_args(argv)
    failure = args.out / "reports" / "failure.txt"
    try:
        report = run(args.archive, args.rooms, args.out)
    except Exception:
        # A scheduled run has no console, so what went wrong is left where the reports are.
        failure.parent.mkdir(parents=True, exist_ok=True)
        failure.write_text(traceback.format_exc(), encoding="utf-8")
        raise
    failure.unlink(missing_ok=True)
    print(f"report written to {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
