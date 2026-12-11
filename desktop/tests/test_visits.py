import datetime as dt

from lighting_data.rooms import Room
from lighting_data.visits import Levels, Timeline, describe, occupied_spans

MIDNIGHT = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
FIVE_MINUTES = dt.timedelta(minutes=5)

ROOM = Room(
    name="kitchen",
    occupancy="binary_sensor.kitchen",
    clear_delay=FIVE_MINUTES,
    lights=("light.sink", "light.table"),
    context={"offset": "input_number.offset"},
    level_scenes="scene.kitchen_level_{}",
    layout_changes=(MIDNIGHT + dt.timedelta(hours=12),),
)


def at(minutes: float) -> dt.datetime:
    return MIDNIGHT + dt.timedelta(minutes=minutes)


def test_a_short_absence_does_not_end_a_stay():
    changes = [(at(0), "on"), (at(10), "off"), (at(12), "on"), (at(20), "off"), (at(40), "on"), (at(45), "off")]

    assert occupied_spans(changes, FIVE_MINUTES) == [(at(0), at(20)), (at(40), at(45))]


def test_a_stay_still_in_progress_is_left_out():
    changes = [(at(0), "on"), (at(10), "off"), (at(30), "on")]

    assert occupied_spans(changes, FIVE_MINUTES) == [(at(0), at(10))]


def test_a_sensor_dropping_out_ends_the_stay():
    changes = [(at(0), "on"), (at(10), None), (at(30), "on"), (at(31), "off")]

    assert occupied_spans(changes, FIVE_MINUTES) == [(at(0), at(10)), (at(30), at(31))]


def test_a_timeline_answers_with_the_latest_change_before_the_moment():
    timeline = Timeline()
    timeline.add("light.sink", at(1), "off")
    timeline.add("light.sink", at(5), "on")
    timeline.add("light.sink", at(6), "on")

    assert timeline.at("light.sink", at(0)) is None
    assert timeline.at("light.sink", at(5)) == "on"
    assert timeline.changes("light.sink") == [(at(1), "off"), (at(5), "on")]


def kitchen_evening() -> Timeline:
    """Someone arrives at 13:00 and the controller lights the sink; they step up a level, which adds
    the table, and step back down shortly before leaving."""
    timeline = Timeline()
    timeline.add("light.sink", at(0), "off")
    timeline.add("light.table", at(0), "off")
    timeline.add("input_number.offset", at(0), "0.0")
    timeline.add("scene.kitchen_level_5", at(0), at(-300).isoformat())
    timeline.add("scene.kitchen_level_5", at(780), (at(780) + dt.timedelta(seconds=1)).isoformat())
    timeline.add("light.sink", at(780) + dt.timedelta(seconds=2), "on")
    timeline.add("input_number.offset", at(782), "1.0")
    timeline.add("scene.kitchen_level_6", at(782), at(782).isoformat())
    timeline.add("light.table", at(782), "on")
    timeline.add("scene.kitchen_level_5", at(838), at(838).isoformat())
    timeline.add("light.table", at(838), "off")
    return timeline


def visit(timeline: Timeline, start: dt.datetime, end: dt.datetime):
    return describe(timeline, ROOM, Levels.of(timeline, ROOM), start, end)


def test_a_visit_records_the_lighting_it_met_kept_and_left():
    found = visit(kitchen_evening(), at(780), at(840))

    assert found.entry_look == "light.sink=on;light.table=off"
    assert found.settled_look == "light.sink=on;light.table=on"
    assert found.exit_look == "light.sink=on;light.table=off"
    assert found.look_changes == 2
    assert found.corrected


def test_a_visit_records_the_controllers_level_on_arrival_and_the_one_it_mostly_had():
    found = visit(kitchen_evening(), at(780), at(840))

    assert (found.entry_level, found.settled_level) == (5, 6)
    assert found.context == {"offset": "0.0"}
    assert found.layout == 1


def test_a_change_of_level_alone_counts_as_a_correction():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "on")
    timeline.add("scene.kitchen_level_1", at(60), at(60).isoformat())
    timeline.add("scene.kitchen_level_2", at(62), at(62).isoformat())

    found = visit(timeline, at(60), at(90))

    assert found.entry_look == found.settled_look
    assert (found.entry_level, found.settled_level) == (1, 2)
    assert found.corrected


def test_a_level_applied_long_before_arrival_is_not_this_visits_choice():
    found = visit(kitchen_evening(), at(10), at(20))

    assert found.entry_level is None
    assert not found.corrected


def test_a_visit_too_short_to_settle_keeps_the_look_it_met():
    arrival = at(780)

    found = visit(kitchen_evening(), arrival, arrival + dt.timedelta(seconds=1))

    assert found.entry_look == found.settled_look == "light.sink=off;light.table=off"
    assert not found.corrected


def test_a_light_never_seen_shows_as_unknown():
    assert visit(Timeline(), at(0), at(10)).entry_look == "light.sink=?;light.table=?"
