import datetime as dt
import json

import pyarrow as pa

from ha_history.store import Archive
from lighting_data.answers import linked, read_answers
from lighting_data.build import answers_table, report

DAY = dt.date(2026, 12, 1)
STAMP = pa.timestamp("us", tz="UTC")


def at(hour: int, minute: int = 0, second: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, 1, hour, minute, second, tzinfo=dt.UTC)


def why(room: str) -> dict:
    return {
        "domain": "notify",
        "service": "mobile_app_phone",
        "service_data": {"title": f"{room}: level 3 to 5", "message": "Why?", "data": {"tag": f"lighting_why_{room}", "timeout": 300}},
    }


def archive_of(tmp_path, events: list[tuple[str, dt.datetime, dict | None]]) -> Archive:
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
                    "data_id": pa.array([n for n, (_, _, data) in enumerate(events) if data is not None], pa.int64()),
                    "shared_data": pa.array([json.dumps(data) for _, _, data in events if data is not None]),
                }
            ),
        },
        completes="events",
    )
    return archive


def test_a_phone_question_is_read_with_what_became_of_it(tmp_path):
    archive = archive_of(
        tmp_path,
        [
            ("phone_question_asked", at(8), {"ask_id": "door_1", "question": "door", "experiment": "who", "message": "Who opened it?"}),
            ("phone_question_answered", at(8, 0, 12), {"ask_id": "door_1", "question": "door", "experiment": "who", "outcome": "answered", "answer": "A child"}),
            ("phone_question_asked", at(9), {"ask_id": "door_2", "question": "door", "experiment": "who", "message": "Who opened it?"}),
            ("phone_question_answered", at(9, 5), {"ask_id": "door_2", "question": "door", "experiment": "who", "outcome": "no_answer", "answer": None}),
            ("phone_question_answered", at(10), {"ask_id": "door_3", "question": "door", "experiment": "who", "outcome": "not_asked", "reason": "phone away"}),
            ("call_service", at(10), {"domain": "light", "service": "turn_on", "service_data": {"entity_id": "light.lamp"}}),
            ("call_service", at(10, 1), None),
        ],
    )

    answered, unanswered, not_asked = read_answers(archive.root)

    assert (answered.question, answered.experiment, answered.message) == ("door", "who", "Who opened it?")
    assert (answered.outcome, answered.answer, answered.asked_at, answered.answered_at) == ("answered", "A child", at(8), at(8, 0, 12))
    assert (unanswered.outcome, unanswered.answer, unanswered.answered_at) == ("no_answer", None, None)
    assert (not_asked.outcome, not_asked.asked_at) == ("not_asked", at(10))


def test_the_newest_answer_counts_and_what_happened_first_is_kept(tmp_path):
    def fate(ask_id, when, outcome, **more):
        return ("phone_question_answered", when, {"ask_id": ask_id, "question": "door", "experiment": "who", "outcome": outcome} | more)

    archive = archive_of(
        tmp_path,
        [
            ("phone_question_asked", at(8), {"ask_id": "late", "question": "door", "message": "Who opened it?"}),
            fate("late", at(8, 5), "no_answer"),
            fate("late", at(12), "answered", answer="A child", source="page"),
            ("phone_question_asked", at(9), {"ask_id": "changed", "question": "door", "message": "Who opened it?"}),
            fate("changed", at(9, 1), "answered", answer="A child", source="phone"),
            fate("changed", at(9, 30), "answered", answer="An adult", source="page"),
            fate("changed", at(9, 35), "no_answer", source="phone"),
            ("phone_question_asked", at(10), {"ask_id": "removed", "question": "door", "message": "Who opened it?"}),
            fate("removed", at(10, 1), "dismissed", source="phone"),
            fate("removed", at(10, 20), "answered", answer="A child", source="page"),
            fate("removed", at(10, 25), "retracted", source="page"),
            ("phone_question_asked", at(11), {"ask_id": "waiting", "question": "door", "message": "Who opened it?"}),
        ],
    )

    late, changed, removed = read_answers(archive.root)

    assert (late.outcome, late.answer, late.answered_at, late.first_outcome, late.asked_at) == ("answered", "A child", at(12), "no_answer", at(8))
    assert (changed.outcome, changed.answer, changed.answered_at, changed.first_outcome) == ("answered", "An adult", at(9, 30), "answered")
    assert (removed.outcome, removed.answer, removed.answered_at, removed.first_outcome) == ("dismissed", None, None, "dismissed")


def test_a_why_prompt_put_by_the_script_is_read_like_the_ones_before_it(tmp_path):
    archive = archive_of(
        tmp_path,
        [
            (
                "phone_question_asked",
                at(8, 0, 30),
                {"ask_id": "why_1", "question": "lighting_why", "experiment": "lighting_why", "title": "Den: level 3 to 5", "message": "Why?", "details": {"room": "den", "level_before": 3}},
            ),
            ("call_service", at(8, 0, 30), {"domain": "notify", "service": "mobile_app_phone", "service_data": {"title": "Den: level 3 to 5", "message": "Why?", "data": {"tag": "ask_why_1"}}}),
            ("mobile_app_notification_action", at(8, 1), {"action": "REPLY", "reply_text": "reading", "tag": "ask_why_1", "ask_id": "why_1"}),
            ("phone_question_answered", at(8, 1), {"ask_id": "why_1", "question": "lighting_why", "experiment": "lighting_why", "outcome": "answered", "answer": "reading", "source": "phone"}),
            ("call_service", at(9), why("den")),
        ],
    )

    class Made:
        def __init__(self, room, moment):
            self.room, self.moment = room, moment

    by_script, on_its_own = linked(read_answers(archive.root), [Made("den", at(8, 0, 10))])

    assert (by_script.question, by_script.room, by_script.message, by_script.answer) == ("why", "den", "Den: level 3 to 5", "reading")
    assert (by_script.experiment, by_script.decision, by_script.first_outcome) == ("lighting_why", at(8, 0, 10), "answered")
    assert (on_its_own.question, on_its_own.experiment, on_its_own.outcome, on_its_own.first_outcome) == ("why", "lighting_why", "no_answer", "no_answer")


def test_a_why_prompt_is_answered_swiped_away_or_left(tmp_path):
    archive = archive_of(
        tmp_path,
        [
            ("call_service", at(8), why("den")),
            ("mobile_app_notification_action", at(8, 1), {"action": "REPLY", "reply_text": "reading", "tag": "lighting_why_den"}),
            ("call_service", at(9), why("den")),
            ("mobile_app_notification_cleared", at(9, 0, 20), {"tag": "lighting_why_den"}),
            ("call_service", at(10), why("hall")),
            ("mobile_app_notification_cleared", at(10, 5, 1), {"tag": "lighting_why_hall"}),
            ("call_service", at(11), why("den")),
        ],
    )

    replied, swiped, timed_out, left = read_answers(archive.root)

    assert (replied.question, replied.room, replied.outcome, replied.answer, replied.answered_at) == ("why", "den", "answered", "reading", at(8, 1))
    assert replied.message == "den: level 3 to 5"
    assert (swiped.outcome, swiped.answer) == ("dismissed", None)
    assert (timed_out.room, timed_out.outcome) == ("hall", "no_answer")
    assert left.outcome == "no_answer"


def test_an_answer_about_a_room_points_at_the_decision_it_was_asked_about(tmp_path):
    archive = archive_of(tmp_path, [("call_service", at(8, 0, 30), why("den")), ("call_service", at(9), why("den"))])

    class Made:
        def __init__(self, room, moment):
            self.room, self.moment = room, moment

    about_the_press, about_nothing = linked(read_answers(archive.root), [Made("den", at(7)), Made("den", at(8, 0, 10)), Made("hall", at(8, 0, 20))])

    assert about_the_press.decision == at(8, 0, 10)
    assert about_nothing.decision is None


def test_the_answers_table_and_report_hold_every_question(tmp_path):
    archive = archive_of(
        tmp_path,
        [
            ("call_service", at(8), why("den")),
            ("mobile_app_notification_action", at(8, 1), {"action": "REPLY", "reply_text": "reading", "tag": "lighting_why_den"}),
            ("phone_question_answered", at(10), {"ask_id": "door_3", "question": "door", "outcome": "not_asked"}),
        ],
    )
    answers = read_answers(archive.root)

    first, second = answers_table(answers).to_pylist()

    assert (first["question"], first["room"], first["outcome"], first["answer"]) == ("why", "den", "answered", "reading")
    assert (second["question"], second["outcome"], second["first_outcome"], second["answered_at"], second["decision"]) == ("door", "not_asked", "not_asked", None, None)
    assert "asked on the phone, why: answered 1" in report([], [], answers)
