import datetime as dt
import json

import pyarrow as pa

from ha_history.store import Archive
from lighting_data.build import report, watched_table
from lighting_data.watched import linked, read_watched

DAY = dt.date(2026, 12, 1)
STAMP = pa.timestamp("us", tz="UTC")
BRIGHT = {"light.lamp": "on@255", "light.ceiling": "on@255"}
DIM = {"light.lamp": "on@40", "light.ceiling": "off"}


def at(hour: int, minute: int = 0, second: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, 1, hour, minute, second, tzinfo=dt.UTC)


def arrival(room: str, moment: dt.datetime, look: dict, would_choose: dict | None, agrees: bool | None) -> dict:
    return {
        "room": room,
        "kind": "arrival",
        "moment": moment.isoformat(),
        "slot": "evening",
        "look": look,
        "would_choose": would_choose,
        "policy_look": None if would_choose is None else 2,
        "agrees": agrees,
    }


def archive_of(tmp_path, events: list[tuple[str, dt.datetime, dict]]) -> Archive:
    archive = Archive(tmp_path / "archive")
    archive.publish(
        DAY,
        {
            "events": pa.table(
                {
                    "event_type": pa.array([kind for kind, _, _ in events]),
                    "data_id": pa.array(range(len(events)), pa.int64()),
                    "time_fired": pa.array([when for _, when, _ in events], STAMP),
                }
            ),
            "event_data": pa.table(
                {
                    "data_id": pa.array(range(len(events)), pa.int64()),
                    "shared_data": pa.array([json.dumps(data) for _, _, data in events]),
                }
            ),
        },
        completes="events",
    )
    return archive


class Made:
    def __init__(self, room, moment, corrected=False, kinds=("arrival",)):
        self.room, self.moment, self.corrected, self.kinds = room, moment, corrected, kinds


def test_a_watched_arrival_is_read_at_the_moment_of_arrival_not_when_it_was_reported(tmp_path):
    archive = archive_of(
        tmp_path,
        [
            ("scene_automation_decision", at(18, 0, 15), arrival("den", at(18), DIM, DIM, True)),
            ("scene_automation_decision", at(19, 0, 15), arrival("den", at(19), BRIGHT, None, None)),
            ("call_service", at(19, 30), {"domain": "light", "service": "turn_on"}),
        ],
    )

    agreed, no_choice = read_watched(archive.root)

    assert (agreed.room, agreed.moment, agreed.slot, agreed.look, agreed.would_choose, agreed.policy_look, agreed.agrees) == (
        "den",
        at(18),
        "evening",
        DIM,
        DIM,
        2,
        True,
    )
    assert (no_choice.moment, no_choice.would_choose, no_choice.policy_look, no_choice.agrees) == (at(19), None, None, None)


def test_a_watched_arrival_points_at_the_tables_decision_for_the_same_arrival(tmp_path):
    archive = archive_of(
        tmp_path,
        [
            ("scene_automation_decision", at(18, 0, 15), arrival("den", at(18), BRIGHT, DIM, False)),
            ("scene_automation_decision", at(19, 0, 15), arrival("den", at(19), DIM, DIM, True)),
            ("scene_automation_decision", at(20, 0, 15), arrival("hall", at(20), DIM, DIM, True)),
        ],
    )
    made = [
        Made("den", at(18, 0, 1), corrected=True),
        Made("den", at(18, 0, 3), kinds=("press",)),
        Made("den", at(19, 0, 0)),
        Made("den", at(20, 0, 0)),
    ]

    corrected, left_alone, unmatched = linked(read_watched(archive.root), made)

    assert (corrected.decision, corrected.corrected) == (at(18, 0, 1), True)
    assert (left_alone.decision, left_alone.corrected) == (at(19), False)
    assert (unmatched.decision, unmatched.corrected) == (None, None)


def test_the_watched_table_and_report_say_how_often_the_room_showed_the_policys_look(tmp_path):
    archive = archive_of(
        tmp_path,
        [
            ("scene_automation_decision", at(18, 0, 15), arrival("den", at(18), BRIGHT, DIM, False)),
            ("scene_automation_decision", at(19, 0, 15), arrival("den", at(19), DIM, DIM, True)),
            ("scene_automation_decision", at(20, 0, 15), arrival("den", at(20), BRIGHT, None, None)),
        ],
    )
    watched = linked(read_watched(archive.root), [Made("den", at(18), corrected=True), Made("den", at(19))])

    differed, agreed, no_choice = watched_table(watched).to_pylist()

    assert (differed["agrees"], differed["corrected"], json.loads(differed["would_choose"])) == (False, True, DIM)
    assert (agreed["agrees"], agreed["corrected"], json.loads(agreed["look"])) == (True, False, DIM)
    assert (no_choice["agrees"], no_choice["would_choose"], no_choice["policy_look"], no_choice["decision"]) == (None, None, None, None)
    assert (
        "watched by the integration, den: 3 arrivals; the room showed the policy's look in 1 (an occupant then changed 0), "
        "something else in 1 (changed 1), no comparison in 1"
    ) in report([], [], [], watched)


def test_an_archive_without_watched_arrivals_gives_none(tmp_path):
    archive = archive_of(tmp_path, [("call_service", at(8), {"domain": "light", "service": "turn_on"})])

    assert read_watched(archive.root) == []
