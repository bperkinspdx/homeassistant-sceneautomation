import datetime as dt

from lighting_data.rooms import Departure, Room
from lighting_data.visits import Levels, Timeline, describe, empty_house, occupied_spans

MIDNIGHT = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
FIVE_MINUTES = dt.timedelta(minutes=5)

ROOM = Room(
    name="kitchen",
    occupancy="binary_sensor.kitchen",
    clear_delay=FIVE_MINUTES,
    lights=("light.sink", "light.table"),
    own_controls=frozenset(),
    indicator=None,
    context={"offset": "input_number.offset"},
    level_scenes="scene.kitchen_level_{}",
    layout_changes=(MIDNIGHT + dt.timedelta(hours=12),),
    sensors={"motion": "binary_sensor.kitchen_motion", "radar": "binary_sensor.kitchen_radar"},
    stopped="binary_sensor.kitchen_stopped",
)
LEAVING = Departure("sensor.hall_button", frozenset({"held", "single"}), "binary_sensor.front_door", "on", dt.timedelta(minutes=5))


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


def visit(timeline: Timeline, start: dt.datetime, end: dt.datetime, indications=()):
    return describe(timeline, ROOM, Levels.of(timeline, ROOM), list(indications), None, start, end)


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


def test_a_visit_counts_who_changed_its_lights():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "off")
    timeline.add("light.table", at(0), "off")
    timeline.add("light.sink", at(60), "on", "controller")
    timeline.add("light.table", at(61), "on", "person")
    timeline.add("light.table", at(70), "off", "device")
    timeline.add("light.sink", at(200), "off", "controller")

    assert visit(timeline, at(60), at(90)).changes_by == {"controller": 1, "person": 1, "device": 1}


def test_a_light_coming_back_online_is_not_a_change_someone_made():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "on")
    timeline.add("light.sink", at(61), None, "device")
    timeline.add("light.sink", at(62), "on", "device")
    timeline.add("light.sink", at(63), "off", "device")

    assert visit(timeline, at(60), at(90)).changes_by == {"device": 1}


def test_switching_a_light_at_the_device_does_not_change_what_was_asked_for():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "off")
    timeline.add("light.table", at(0), "off")
    timeline.add("light.sink", at(60), "on", "controller")
    timeline.add("light.sink", at(62), "off", "device")
    timeline.add("light.table", at(63), "on", "device")

    found = visit(timeline, at(60), at(90))

    assert found.settled_look == found.exit_look == "light.sink=on;light.table=off"
    assert not found.corrected
    assert found.changes_by == {"controller": 1, "device": 2}


def test_a_light_set_again_after_dropping_out_takes_the_new_value():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "off")
    timeline.add("light.sink", at(10), "on@64", "controller")
    timeline.add("light.sink", at(20), None)
    timeline.add("light.sink", at(30), "on@254", "controller")

    assert timeline.asked("light.sink", at(25)) == "on@64"
    assert timeline.asked("light.sink", at(31)) == "on@254"


def test_a_change_at_a_rooms_own_wall_control_is_what_was_asked_for():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "off")
    timeline.add("light.sink", at(60), "on", "controller")
    timeline.add("light.sink", at(62), "off", "wall")

    found = visit(timeline, at(60), at(90))

    assert found.settled_look.startswith("light.sink=off")
    assert found.corrected


def test_the_controller_flashing_a_light_is_feedback_not_lighting():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "off")
    timeline.add("light.sink", at(60), "on@64", "controller")
    timeline.add("light.sink", at(62), "on@255", "indication")
    timeline.add("light.sink", at(63), "off", "indication")
    signalled = [(at(30), "limit"), (at(62), "limit"), (at(120), "limit")]

    found = visit(timeline, at(60), at(90), signalled)

    assert found.settled_look.startswith("light.sink=on@64")
    assert found.changes_by == {"controller": 1}
    assert found.indications == {"limit": 1}


def test_a_light_that_comes_back_reporting_off_was_not_asked_to_be_off():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "off")
    timeline.add("light.sink", at(10), "on", "controller")
    timeline.add("light.sink", at(20), None, "device")
    timeline.add("light.sink", at(30), "off", "device")

    assert timeline.at("light.sink", at(31)) == "off"
    assert timeline.asked("light.sink", at(31)) == "on"


def test_the_first_value_known_stands_in_until_something_is_asked():
    timeline = Timeline()
    timeline.add("light.sink", at(0), "on", "device")
    timeline.add("light.sink", at(5), "off", "device")

    assert timeline.asked("light.sink", at(6)) == "on"


def test_a_visit_names_the_sensors_that_saw_it():
    timeline = Timeline()
    timeline.add("binary_sensor.kitchen_motion", at(0), "off")
    timeline.add("binary_sensor.kitchen_radar", at(0), "off")
    timeline.add("binary_sensor.kitchen_radar", at(55), "on")
    timeline.add("binary_sensor.kitchen_motion", at(70), "on")
    timeline.add("binary_sensor.kitchen_motion", at(71), "off")
    timeline.add("binary_sensor.kitchen_radar", at(100), "off")

    assert visit(timeline, at(60), at(90)).seen_by == ("motion", "radar")
    assert visit(timeline, at(75), at(90)).seen_by == ("radar",)
    assert visit(timeline, at(110), at(120)).seen_by == ()


def test_a_visit_knows_whether_the_controller_was_stopped_when_it_began():
    timeline = Timeline()
    timeline.add("binary_sensor.kitchen_stopped", at(0), "off")
    timeline.add("binary_sensor.kitchen_stopped", at(50), "on")

    assert not visit(timeline, at(10), at(20)).stopped
    assert visit(timeline, at(60), at(90)).stopped


def test_nobody_is_home_from_the_leaving_signal_until_the_door_next_opens():
    timeline = Timeline()
    timeline.add("sensor.hall_button", at(0), "")
    timeline.add("binary_sensor.front_door", at(0), "off")
    timeline.add("binary_sensor.front_door", at(99), "on")
    timeline.add("sensor.hall_button", at(100), "held")
    timeline.add("sensor.hall_button", at(101), "")
    timeline.add("binary_sensor.front_door", at(102), "off")
    timeline.add("binary_sensor.front_door", at(103), "on")
    timeline.add("binary_sensor.front_door", at(104), "off")
    timeline.add("binary_sensor.front_door", at(300), "on")
    timeline.add("sensor.hall_button", at(400), "single")

    first, second = empty_house(timeline, LEAVING)

    assert first == (at(105), at(300))
    assert second[0] == at(405) and second[1].year == dt.MAXYEAR
    assert empty_house(timeline, None) == []
