"""Answers: what the household said when it was asked something on the phone.

A question is put by the `Ask on Phone` script, which fires an event when it asks. Everything that
then becomes of the question fires another: an answer on the phone or on the questions page, a
changed or removed answer, a swipe, the notification running out. The newest answer is the one a
question has, and what happened first is kept beside it, because not answering at the time is an
outcome too.

A "why" prompt follows a lighting adjustment. It is one of the script's questions; the archive also
holds "why" prompts that were notifications of their own, and those are read from the notification
and from what the phone reported under its tag.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from .decisions import Decision
from .events import read_events

# What a "why" prompt is called in the table, whichever way it reached the phone.
WHY = "why"
# The id the script asks a "why" prompt under, which is also what its answers are for.
WHY_ASKED_AS = "lighting_why"
# The tag of a "why" prompt that is a notification of its own, followed by the room it asks about.
WHY_TAG = "lighting_why_"
# How long a "why" prompt stays on the phone when its notification does not say.
_WHY_SECONDS = 300
# The phone reports a notification that timed out as cleared; one cleared this close to its time
# limit ran out and was not swiped away.
_TIMED_OUT = dt.timedelta(seconds=5)
# A "why" prompt follows the adjustment it asks about once the adjusting has stopped.
_ASKED_AFTER = dt.timedelta(minutes=2)

_ASKED, _ANSWERED = "phone_question_asked", "phone_question_answered"
# An answer and its removal are the household's word on a question. The other outcomes only say
# what happened to the notification, so they never undo an answer given earlier.
_DECIDES = {"answered", "retracted"}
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
    first_outcome: str
    decision: dt.datetime | None = None


def _events(archive: Path) -> list[tuple[str, dt.datetime, dict]]:
    """Every archived event that asks the phone something or reports what came of it, in time order."""
    found = []
    for kind, when, data in read_events(archive, ["call_service", _ASKED, _ANSWERED, _REPLIED, _CLEARED]):
        if kind == "call_service":
            if data.get("domain") != "notify":
                continue
            data = (data.get("service_data") or {}) | {"sent": (data.get("service_data") or {}).get("data") or {}}
            if not str(data["sent"].get("tag", "")).startswith(WHY_TAG):
                continue
        found.append((kind, when, data))
    return found


def read_answers(archive: Path) -> list[Answer]:
    """Every question put to the phone in the archive, with what became of it."""
    events = _events(archive)
    asked: dict[str, tuple[dt.datetime, dict]] = {}
    fates: dict[str, list[tuple[dt.datetime, dict]]] = defaultdict(list)
    responses: dict[str, list[tuple[str, dt.datetime, dict]]] = defaultdict(list)
    for kind, when, data in events:
        if kind == _ASKED:
            asked[data.get("ask_id")] = (when, data)
        elif kind == _ANSWERED:
            fates[data.get("ask_id")].append((when, data))
        elif kind in (_REPLIED, _CLEARED):
            responses[data.get("tag")].append((kind, when, data))
    found = [_asked(asked.get(ask_id), became) for ask_id, became in fates.items() if ask_id]
    found += [_why(when, data, responses[data["sent"]["tag"]]) for kind, when, data in events if kind == "call_service"]
    return sorted(found, key=lambda answer: answer.asked_at)


def _asked(put: tuple[dt.datetime, dict] | None, became: list[tuple[dt.datetime, dict]]) -> Answer:
    """What became of one of the script's questions, from everything fired about it, in time order."""
    first_at, first = became[0]
    asked_at, question = put or (first_at, {})
    decided = [fate for fate in became if fate[1].get("outcome") in _DECIDES]
    answered = decided[-1] if decided and decided[-1][1].get("outcome") == "answered" else None
    left = [data.get("outcome") for _, data in became if data.get("outcome") not in _DECIDES]
    why = (first.get("question") or question.get("question")) == WHY_ASKED_AS
    room = (question.get("details") or {}).get("room")
    return Answer(
        asked_at=asked_at,
        question=WHY if why else first.get("question") or question.get("question") or "adhoc",
        experiment=first.get("experiment") or question.get("experiment"),
        room=str(room) if room else None,
        message=question.get("title") if why else question.get("message"),
        outcome="answered" if answered else left[-1] if left else "no_answer",
        answer=str(answered[1]["answer"]) if answered and answered[1].get("answer") is not None else None,
        answered_at=answered[0] if answered else None,
        first_outcome=first.get("outcome") or "no_answer",
    )


def _why(asked_at: dt.datetime, prompt: dict, responses: list[tuple[str, dt.datetime, dict]]) -> Answer:
    """What became of one "why" prompt, from what the phone reported under its tag while it was up."""
    sent = prompt["sent"]
    expires = asked_at + dt.timedelta(seconds=float(sent.get("timeout") or _WHY_SECONDS))
    during = [response for response in responses if asked_at <= response[1] <= expires + _TIMED_OUT]
    reply = next((response for response in during if response[0] == _REPLIED and response[2].get("reply_text")), None)
    swiped = next((response for response in during if response[0] == _CLEARED and response[1] < expires - _TIMED_OUT), None)
    outcome = "answered" if reply else "dismissed" if swiped else "no_answer"
    return Answer(
        asked_at=asked_at,
        question=WHY,
        experiment=WHY_ASKED_AS,
        room=str(sent["tag"])[len(WHY_TAG) :],
        message=prompt.get("title"),
        outcome=outcome,
        answer=reply[2]["reply_text"] if reply else None,
        answered_at=reply[1] if reply else None,
        first_outcome=outcome,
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
