import assert from "node:assert/strict";
import test from "node:test";

import { clock, daysApart, eventsFrom, questions, when } from "./questions-card.js";

const at = (minute, second = 0) => new Date(Date.UTC(2026, 11, 1, 8, minute, second)).toISOString().replace("Z", "000+00:00");
const ms = (minute, second = 0) => Date.UTC(2026, 11, 1, 8, minute, second);
const asked = (id, minute, more = {}) => ({ s: at(minute), a: { event: "asked", ask_id: id, message: "Who was it?", choices: ["A child", "An adult"], minutes: 5, ...more } });
const became = (id, minute, outcome, more = {}) => ({ s: at(minute), a: { event: "answered", ask_id: id, outcome, ...more } });
const read = (rows, now = ms(59)) => questions(eventsFrom(rows), now);

test("states that are not an event of a question are left out", () => {
  const found = eventsFrom([{ s: "unknown", a: {} }, { s: "unavailable", a: { ask_id: "x", event: "asked" } }, { s: at(1), a: {} }, undefined, asked("door_1", 2)]);
  assert.equal(found.length, 1);
  assert.equal(found[0].ask_id, "door_1");
  assert.equal(found[0].at, ms(2));
});

test("a live state and a history row for the same event are one event", () => {
  const [one] = read([asked("door_1", 2), { state: at(2), attributes: asked("door_1", 2).a }]);
  assert.equal(one.id, "door_1");
  assert.equal(read([asked("door_1", 2), { state: at(2), attributes: asked("door_1", 2).a }]).length, 1);
});

test("a question nobody has answered says what became of its notification", () => {
  const [left, swiped, waiting, abandoned] = read(
    [asked("d", 0), became("d", 5, "no_answer"), asked("c", 10), became("c", 11, "dismissed", { source: "phone" }), asked("b", 20, { minutes: 60 }), asked("a", 57)],
    ms(59),
  ).reverse();
  assert.deepEqual([left.status, swiped.status, waiting.status, abandoned.status], ["left", "dismissed", "on_phone", "on_phone"]);
  assert.equal(read([asked("a", 0)], ms(6))[0].status, "left");
  assert.equal(left.answer, null);
});

test("the newest answer is the one a question has", () => {
  const [one] = read([
    asked("door_1", 0),
    became("door_1", 1, "answered", { answer: "A child", source: "phone" }),
    became("door_1", 30, "answered", { answer: "An adult", source: "page" }),
  ]);
  assert.deepEqual([one.status, one.answer, one.answeredAt, one.answeredOn, one.fates], ["answered", "An adult", ms(30), "page", 2]);
});

test("an answer given after the notification went unanswered still counts", () => {
  const [one] = read([asked("door_1", 0), became("door_1", 5, "no_answer"), became("door_1", 40, "answered", { answer: "A child", source: "page" })]);
  assert.deepEqual([one.status, one.answer], ["answered", "A child"]);
});

test("a notification running out or being swiped away later does not undo an answer", () => {
  const [one] = read([
    asked("why_1", 0, { choices: null }),
    became("why_1", 1, "answered", { answer: "too dim", source: "phone" }),
    became("why_1", 6, "no_answer", { source: "phone" }),
    became("why_1", 7, "dismissed", { source: "phone" }),
  ]);
  assert.deepEqual([one.status, one.answer, one.choices], ["answered", "too dim", []]);
});

test("a removed answer leaves the question open, and it can be answered again", () => {
  const rows = [asked("door_1", 0), became("door_1", 1, "answered", { answer: "A child" }), became("door_1", 2, "retracted", { source: "page" })];
  assert.deepEqual([read(rows)[0].status, read(rows)[0].answer], ["removed", null]);
  assert.equal(read([...rows, became("door_1", 3, "answered", { answer: "An adult" })])[0].answer, "An adult");
});

test("a question that was never put on the phone is not listed", () => {
  assert.deepEqual(read([became("door_9", 1, "not_asked", { reason: "phone away" }), became("door_8", 2, "answered", { answer: "A child" })]), []);
});

test("questions come newest first whatever order their events arrive in", () => {
  const rows = [became("b", 12, "answered", { answer: "A child" }), asked("c", 20), asked("a", 0), asked("b", 10)];
  assert.deepEqual(read(rows).map((question) => question.id), ["c", "b", "a"]);
});

test("an answer that is not text is shown as written", () => {
  const [one] = read([asked("why_1", 0, { title: 12, message: "Why?" }), became("why_1", 1, "answered", { answer: 7 })]);
  assert.deepEqual([one.answer, one.title], ["7", "12"]);
});

test("a moment is named the way someone would say it that day", () => {
  const locale = { language: "en-GB", time_format: "24" };
  const now = new Date(2026, 11, 13, 9, 0).getTime();
  assert.equal(when(new Date(2026, 11, 13, 8, 34).getTime(), now, locale), "Today 08:34");
  assert.equal(when(new Date(2026, 11, 12, 21, 32).getTime(), now, locale), "Yesterday 21:32");
  assert.equal(when(new Date(2026, 11, 11, 21, 32).getTime(), now, locale), "Fri 11 Dec, 21:32");
  assert.match(clock(new Date(2026, 11, 13, 20, 5).getTime(), { language: "en-US", time_format: "12" }), /^8:05\sPM$/);
  assert.equal(daysApart(new Date(2026, 11, 12, 23, 59).getTime(), new Date(2026, 11, 13, 0, 1).getTime()), 1);
});
