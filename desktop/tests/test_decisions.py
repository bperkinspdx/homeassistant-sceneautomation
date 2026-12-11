import datetime as dt
from zoneinfo import ZoneInfo

from lighting_data.decisions import decide
from lighting_data.rooms import House, Room
from lighting_data.visits import Levels, Timeline, describe

MIDNIGHT = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
SECOND = dt.timedelta(seconds=1)

ROOM = Room(
    name="den",
    occupancy="binary_sensor.den",
    clear_delay=dt.timedelta(minutes=5),
    lights=("light.lamp", "light.table"),
    own_controls=frozenset({"light.table"}),
    indicator=None,
    context={"offset": "input_number.offset", "tv": "media_player.tv"},
    level_scenes="scene.den_level_{}",
    layout_changes=(),
    sensors={},
    stopped="binary_sensor.den_stopped",
    buttons=("event.den_up", "event.den_down"),
    activity={"tv": "media_player.tv"},
    settings=("input_number.offset",),
)
HOUSE = House(ZoneInfo("UTC"), (ROOM,), frozenset(), {}, None, None, MIDNIGHT + dt.timedelta(days=1))
LAMP_ONLY = "light.lamp=on;light.table=off"
LAMP_AND_TABLE = "light.lamp=on;light.table=on"


def at(minutes: float, seconds: float = 0) -> dt.datetime:
    return MIDNIGHT + dt.timedelta(minutes=minutes, seconds=seconds)


def dark_den() -> Timeline:
    timeline = Timeline()
    timeline.add("light.lamp", at(0), "off")
    timeline.add("light.table", at(0), "off")
    timeline.add("media_player.tv", at(0), "off")
    timeline.add("binary_sensor.den_stopped", at(0), "off")
    return timeline


def lit(timeline: Timeline, when: dt.datetime, level: int, lamp: str, table: str = "off") -> None:
    """The controller applies a level: the scene fires and the lights follow a second later."""
    timeline.add(f"scene.den_level_{level}", when, when.isoformat())
    timeline.add("light.lamp", when + SECOND, lamp, "controller")
    timeline.add("light.table", when + SECOND, table, "controller")


def press(timeline: Timeline, button: str, when: dt.datetime) -> None:
    timeline.add(f"event.den_{button}", when, when.isoformat())


def stay(timeline: Timeline, start: dt.datetime, end: dt.datetime, nobody_home: bool = False):
    visit = describe(timeline, ROOM, [], None, start, end, nobody_home)
    return decide(timeline, ROOM, Levels.of(timeline, ROOM), visit, HOUSE)


def evening() -> Timeline:
    """Someone arrives at 13:00 and the controller lights the lamp. Two minutes later they press up,
    which adds the table light, and shortly before leaving at 14:00 they press down again."""
    timeline = dark_den()
    lit(timeline, at(780, 1), 5, "on")
    press(timeline, "up", at(782))
    lit(timeline, at(782, 0.2), 6, "on", "on")
    press(timeline, "down", at(838))
    lit(timeline, at(838, 0.2), 5, "on", "off")
    return timeline


def test_a_stay_is_split_at_what_the_occupant_does():
    arrival, up, down = stay(evening(), at(780), at(840))

    assert [d.kinds for d in (arrival, up, down)] == [("arrival",), ("press",), ("press",)]
    assert [(d.look, d.level) for d in (arrival, up, down)] == [(LAMP_ONLY, 5), (LAMP_AND_TABLE, 6), (LAMP_ONLY, 5)]
    assert [d.stood for d in (arrival, up, down)] == [dt.timedelta(minutes=m) for m in (2, 56, 2)]
    assert [d.ended_by for d in (arrival, up, down)] == ["press", "press", "left"]
    assert (up.before_look, up.before_level) == (LAMP_ONLY, 5)
    assert arrival.before_look == "light.lamp=off;light.table=off"


def test_a_choice_adjusted_within_two_minutes_was_not_what_was_wanted():
    arrival, up, down = stay(evening(), at(780), at(840))

    assert arrival.corrected
    assert (arrival.wanted_look, arrival.wanted_level) == (LAMP_AND_TABLE, 6)
    assert not up.corrected and not down.corrected
    assert [d.chosen_by for d in (arrival, up, down)] == ["controller", "occupant", "occupant"]


def test_presses_in_quick_succession_are_one_adjustment():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    for seconds, level in ((0, 6), (4, 7), (9, 8)):
        press(timeline, "up", at(70, seconds))
        lit(timeline, at(70, seconds + 0.2), level, f"on@{level}", "on")

    arrival, adjustment = stay(timeline, at(60), at(90))

    assert adjustment.moment == at(70)
    assert (adjustment.look, adjustment.level) == ("light.lamp=on@8;light.table=on", 8)
    assert not arrival.corrected


def test_the_controller_changing_the_lighting_by_itself_ends_a_choice_without_making_one():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    lit(timeline, at(90), 7, "on", "on")
    press(timeline, "down", at(100))
    lit(timeline, at(100, 0.2), 5, "on", "off")

    arrival, down = stay(timeline, at(60), at(120))

    assert (arrival.stood, arrival.ended_by) == (dt.timedelta(minutes=30), "controller")
    assert not arrival.corrected
    assert (down.before_look, down.before_level) == (LAMP_AND_TABLE, 7)


def test_the_same_level_applied_again_changes_nothing():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    lit(timeline, at(75), 5, "on")

    (arrival,) = stay(timeline, at(60), at(90))

    assert (arrival.stood, arrival.ended_by) == (dt.timedelta(minutes=30), "left")


def test_arriving_while_the_controller_is_stopped_is_not_a_decision():
    timeline = dark_den()
    timeline.add("binary_sensor.den_stopped", at(50), "on")
    press(timeline, "up", at(70))
    lit(timeline, at(70, 0.2), 4, "on")

    (resumed,) = stay(timeline, at(60), at(90))

    assert (resumed.kinds, resumed.level) == (("press",), 4)
    assert stay(timeline, at(100), at(110)) == []


def test_changing_a_light_in_the_app_or_at_its_wall_control_is_a_decision():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    timeline.add("light.lamp", at(70), "on@40", "person")
    timeline.add("light.table", at(80), "on", "wall")
    timeline.add("light.lamp", at(85), "off", "device")

    arrival, app, wall = stay(timeline, at(60), at(90))

    assert (app.kinds, app.look, app.level) == (("app",), "light.lamp=on@40;light.table=off", 5)
    assert (wall.kinds, wall.look) == (("wall",), "light.lamp=on@40;light.table=on")
    assert (app.chosen_by, wall.ended_by) == ("occupant", "left")


def test_switching_the_television_on_is_a_decision_nobody_made():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    timeline.add("media_player.tv", at(65), None)
    timeline.add("media_player.tv", at(66), "off")
    timeline.add("media_player.tv", at(70), "playing")

    arrival, television = stay(timeline, at(60), at(90))

    assert (television.kinds, television.changed, television.chosen_by) == (("tv",), {"tv": "playing"}, "nobody")
    assert television.context["tv"] == "off"
    assert (television.look, television.level) == (LAMP_ONLY, 5)
    assert arrival.ended_by == "tv" and not arrival.corrected


def test_a_press_right_after_arriving_is_read_against_what_the_controller_chose():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    press(timeline, "up", at(60, 6))
    lit(timeline, at(60, 6.2), 6, "on", "on")

    arrival, up = stay(timeline, at(60), at(90))

    assert (arrival.look, arrival.level) == (LAMP_ONLY, 5)
    assert arrival.corrected and arrival.wanted_level == 6
    assert up.moment == at(60, 6)


def test_a_light_that_was_asked_for_but_out_of_reach_marks_the_decision():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    timeline.add("light.lamp", at(70), None, "device")
    timeline.add("light.lamp", at(71), "off", "device")
    timeline.add("light.table", at(100), None, "device")

    (during,) = stay(timeline, at(60), at(90))
    (after,) = stay(timeline, at(95), at(110))

    assert during.dropped_out and (during.look, during.ended_by) == (LAMP_ONLY, "left")
    assert not after.dropped_out


def test_dimming_on_the_way_out_does_not_correct_the_lighting_the_room_had():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    press(timeline, "down", at(61))
    lit(timeline, at(61, 0.2), 0, "off")

    arrival, down = stay(timeline, at(60), at(61, 10))

    assert down.leaving and not arrival.corrected
    assert (arrival.wanted_look, arrival.wanted_level) == (LAMP_ONLY, 5)


def test_dimming_and_staying_is_a_correction():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    press(timeline, "down", at(61))
    lit(timeline, at(61, 0.2), 3, "on@30")

    arrival, down = stay(timeline, at(60), at(75))

    assert not down.leaving and arrival.corrected
    assert arrival.wanted_level == 3


def test_brightening_just_before_leaving_is_still_a_correction():
    timeline = dark_den()
    lit(timeline, at(60, 1), 5, "on")
    press(timeline, "up", at(61))
    lit(timeline, at(61, 0.2), 6, "on", "on")

    arrival, up = stay(timeline, at(60), at(61, 10))

    assert not up.leaving and arrival.corrected


def test_a_level_applied_long_before_arrival_is_not_this_arrivals_choice():
    timeline = dark_den()
    lit(timeline, at(10), 5, "on")

    (arrival,) = stay(timeline, at(60), at(90))

    assert (arrival.level, arrival.before_level, arrival.chosen_by) == (None, 5, "nobody")


def test_a_decision_carries_what_is_known_about_its_stay_and_its_time():
    timeline = dark_den()

    (early,) = stay(timeline, at(60), at(90), nobody_home=True)
    (later,) = stay(timeline, at(24 * 60 + 60), at(24 * 60 + 90))

    assert (early.nobody_home, early.deliberate, early.stay) == (True, False, at(60))
    assert (later.nobody_home, later.deliberate) == (False, True)
