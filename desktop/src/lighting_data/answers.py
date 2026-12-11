"""Answers: what the household said when it was asked something on the phone.

Two kinds of question reach the phone. A "why" prompt follows a lighting adjustment and offers a
reply box. A phone question is put by the `Ask on Phone` script, which fires an event when it asks
and another when the question's fate is known. Not answering is an outcome too.
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.dataset as ds

from .decisions import Decision

# The tag a "why" prompt carries, followed by the name of the room it asks about.
WHY_TAG = "lighting_why_"
# How long a "why" prompt stays on the phone when its notification does not say.
_WHY_SECONDS = 300
# The phone reports a notification that timed out as cleared; one cleared this close to its time
# limit ran out and was not swiped away.
_TIMED_OUT = dt.timedelta(seconds=5)
# A "why" prompt follows the adjustment it asks about once the adjusting has stopped.
_ASKED_AFTER = dt.timedelta(minutes=2)

_ASKED, _ANSWERED = "phone_question_asked", "phone_question_answered"
_REPLIED, _CLEARED = "mobile_app_notification_action", "mobile_app_notification_cleared"


@dataclass(frozen=True)
class Answer:
    asked_at: dt.datetime
    question: str
    experiment: str | None
    room: str | None
    message: str | None
    outcome: str
    answer: str | None
    answered_at: dt.datetime | None
    decision: dt.datetime | None = None


def _events(archive: Path) -> list[tuple[str, dt.datetime, dict]]:
    """Every archived event that asks the phone something or reports what came of it, in time order."""
    events = ds.dataset(archive / "events", format="parquet", partitioning="hive").to_table(
        columns=["event_type", "time_fired", "data_id"],
        filter=pc.field("event_type").isin(["call_service", _ASKED, _ANSWERED, _REPLIED, _CLEARED]),
    )
    payloads = ds.dataset(archive / "event_data", format="parquet", partitioning="hive").to_table(
        columns=["data_id", "shared_data"], filter=pc.field("data_id").isin(pc.unique(events["data_id"]))
    )
    shared = dict(zip(payloads["data_id"].to_pylist(), payloads["shared_data"].to_pylist(), strict=True))
    found = []
    for kind, when, data_id in zip(*(events[name].to_pylist() for name in events.column_names), strict=True):
        # Event data too large for the recorder to store is absent.
        data = json.loads(shared.get(data_id) or "{}")
        if kind == "call_service":
            if data.get("domain") != "notify":
                continue
            data = (data.get("service_data") or {}) | {"sent": (data.get("service_data") or {}).get("data") or {}}
            if not str(data["sent"].get("tag", "")).startswith(WHY_TAG):
                continue
        found.append((kind, when, data))
    return sorted(found, key=lambda event: event[1])


def read_answers(archive: Path) -> list[Answer]:
    """Every question put to the phone in the archive, with what became of it."""
    events = _events(archive)
    asked: dict[str, tuple[dt.datetime, dict]] = {}
    responses: dict[str, list[tuple[str, dt.datetime, dict]]] = defaultdict(list)
    found: list[Answer] = []
    for kind, when, data in events:
        if kind == _ASKED:
            asked[data.get("ask_id")] = (when, data)
        elif kind in (_REPLIED, _CLEARED):
            responses[data.get("tag")].append((kind, when, data))
        elif kind == _ANSWERED:
            put_at, question = asked.pop(data.get("ask_id"), (when, {}))
            answered = data.get("outcome") == "answered"
            found.append(
                Answer(
                    asked_at=put_at,
                    question=data.get("question") or "adhoc",
                    experiment=data.get("experiment"),
                    room=None,
                    message=question.get("message"),
                    outcome=data.get("outcome") or "no_answer",
                    answer=str(data["answer"]) if answered and data.get("answer") is not None else None,
                    answered_at=when if answered else None,
                )
            )
    for kind, when, data in events:
        if kind == "call_service":
            found.append(_why(when, data, responses[data["sent"]["tag"]]))
    return sorted(found, key=lambda answer: answer.asked_at)


def _why(asked_at: dt.datetime, prompt: dict, responses: list[tuple[str, dt.datetime, dict]]) -> Answer:
    """What became of one "why" prompt, from what the phone reported under its tag while it was up."""
    sent = prompt["sent"]
    expires = asked_at + dt.timedelta(seconds=float(sent.get("timeout") or _WHY_SECONDS))
    during = [response for response in responses if asked_at <= response[1] <= expires + _TIMED_OUT]
    reply = next((response for response in during if response[0] == _REPLIED and response[2].get("reply_text")), None)
    swiped = next((response for response in during if response[0] == _CLEARED and response[1] < expires - _TIMED_OUT), None)
    return Answer(
        asked_at=asked_at,
        question="why",
        experiment=None,
        room=str(sent["tag"])[len(WHY_TAG) :],
        message=prompt.get("title"),
        outcome="answered" if reply else "dismissed" if swiped else "no_answer",
        answer=reply[2]["reply_text"] if reply else None,
        answered_at=reply[1] if reply else None,
    )


def linked(answers: Iterable[Answer], made: Iterable[Decision]) -> list[Answer]:
    """Give each answer about a room the decision it was asked about: the room's last one shortly before."""
    moments: dict[str, list[dt.datetime]] = defaultdict(list)
    for decision in made:
        moments[decision.room].append(decision.moment)
    found = []
    for answer in answers:
        earlier = [m for m in moments.get(answer.room or "", []) if answer.asked_at - _ASKED_AFTER <= m <= answer.asked_at]
        found.append(replace(answer, decision=max(earlier)) if earlier else answer)
    return found
