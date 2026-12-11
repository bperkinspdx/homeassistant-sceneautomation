"""Copy each complete UTC day of recorder history into the archive.

Usage: python -m ha_history.archive --root <archive directory> [--database-url-file <file>]
           [--home-assistant <url> --progress-entity <input_datetime entity>]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import time
import urllib.request
from pathlib import Path
from typing import Protocol

import pyarrow as pa

from .recorder import Recorder
from .store import Archive, last_complete_day, pending_days

_LOG = logging.getLogger("ha_history.archive")
_DEFAULT_URL_FILE = Path.home() / ".config" / "ha" / "recorder_readonly_url"
_DEFAULT_TOKEN_FILE = Path.home() / ".config" / "ha" / "token"


class Source(Protocol):
    datasets: tuple[str, ...]

    def first_day(self, dataset: str) -> dt.date | None: ...

    def count(self, dataset: str, day: dt.date) -> int: ...

    def read(self, dataset: str, day: dt.date) -> dict[str, pa.Table]: ...


class IncompleteDay(RuntimeError):
    """A day read from the source does not hold the number of rows the source reports for it."""


def archive_pending(source: Source, archive: Archive, now: dt.datetime) -> int:
    """Archive every complete day the source still holds and the archive lacks. Returns the day count."""
    last = last_complete_day(now)
    archived = 0
    for dataset in source.datasets:
        first = source.first_day(dataset)
        if first is None:
            continue
        for day in pending_days(first, last, archive.archived_days(dataset)):
            started = time.monotonic()
            tables = source.read(dataset, day)
            rows = tables[dataset].num_rows
            expected = source.count(dataset, day)
            if rows != expected:
                raise IncompleteDay(f"{dataset} {day}: read {rows} rows but the source holds {expected}")
            size = archive.publish(day, tables, completes=dataset)
            _LOG.info(
                "%s %s: %d rows, %.1f MB, %.0f s", dataset, day, rows, size / 2**20, time.monotonic() - started
            )
            archived += 1
    return archived


def report_progress(home_assistant: str, token: str, entity_id: str, day: dt.date) -> None:
    """Tell Home Assistant the latest day the archive holds.

    Nothing else notices a run that stops happening, and the recorder trims what is not archived in
    time. With the date kept there, Home Assistant can warn when it stops advancing.
    """
    request = urllib.request.Request(
        f"{home_assistant.rstrip('/')}/api/services/input_datetime/set_datetime",
        data=json.dumps({"entity_id": entity_id, "date": day.isoformat()}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30):
        pass


def _configure_logging(root: Path) -> None:
    log_dir = root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(log_dir / "archive.log", encoding="utf-8")]
    # A windowless scheduled run has no console to write to.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="directory that holds the archive")
    parser.add_argument(
        "--database-url-file",
        type=Path,
        default=_DEFAULT_URL_FILE,
        help="file holding the connection URL of a read-only recorder login (default: %(default)s)",
    )
    parser.add_argument("--home-assistant", help="base URL of Home Assistant, to report the latest archived day to")
    parser.add_argument("--progress-entity", help="input_datetime entity that receives the latest archived day")
    parser.add_argument(
        "--token-file",
        type=Path,
        default=_DEFAULT_TOKEN_FILE,
        help="file holding a Home Assistant access token (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    if bool(args.home_assistant) != bool(args.progress_entity):
        parser.error("--home-assistant and --progress-entity go together")

    _configure_logging(args.root)
    try:
        source = Recorder.connect(args.database_url_file.read_text(encoding="utf-8").strip())
        archive = Archive(args.root)
        try:
            archived = archive_pending(source, archive, dt.datetime.now(dt.UTC))
        finally:
            source.close()
        days = archive.archived_days(source.datasets[0])
        if args.home_assistant and days:
            token = args.token_file.read_text(encoding="utf-8").strip()
            report_progress(args.home_assistant, token, args.progress_entity, max(days))
    except Exception:
        _LOG.exception("archive run failed")
        return 1
    _LOG.info("archive run finished: %d day(s) added", archived)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
