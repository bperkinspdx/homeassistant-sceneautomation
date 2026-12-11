import datetime as dt
import json
import pathlib
import tempfile

import pyarrow as pa

from ha_history.store import Archive
from lighting_data.build import (
    Call,
    _standing_values,
    _tone,
    cause,
    decisions_table,
    read_calls,
    read_indications,
    read_starts,
    read_timeline,
    report,
    to_table,
)
from lighting_data.decisions import decisions
from lighting_data.rooms import load
from lighting_data.visits import visits

DAY = dt.date(2026, 12, 1)
STAMP = pa.timestamp("us", tz="UTC")
CONTROLLER = "c" * 32
PERSON = "a" * 32
BY_SCENE, BY_HAND, BY_FLASH = b"\x01" * 16, b"\x02" * 16, b"\x03" * 16

ROOMS_TOML = f"""
timezone = "America/New_York"
controller_accounts = ["{CONTROLLER}"]
corrections_deliberate_from = "2026-12-02T00:00:00+00:00"

[context]
time_of_day = "sensor.current_tod"

[indications]
limit = [255, 200, 0]

[nobody_home]
after = {{ entity = "sensor.hall_button", states = ["held", "single"] }}
until = {{ entity = "binary_sensor.front_door", state = "on" }}
grace_seconds = 300

[rooms.den]
indicator = "light.den_lamp"
occupancy = "binary_sensor.den"
clear_delay_seconds = 60
level_scenes = "scene.den_level_{{}}"
layout_changes = ["2026-11-01T00:00:00+00:00"]
lights = ["light.den_lamp", "switch.den_plug"]
stopped = "binary_sensor.den_stopped"
buttons = ["event.den_up"]

[rooms.den.sensors]
radar = "binary_sensor.den_radar"

[rooms.den.context]
auto_mode = "input_boolean.den_auto"
"""


def at(hour: int, minute: int = 0, second: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, 1, hour, minute, second, tzinfo=dt.UTC)


def house(tmp_path):
    path = tmp_path / "rooms.toml"
    path.write_text(ROOMS_TOML, encoding="utf-8")
    return load(path)


def account(identifier: str | None) -> bytes | None:
    return None if identifier is None else bytes.fromhex(identifier)


def archive_with_one_visit(tmp_path) -> Archive:
    """Someone is already in the den when the history begins and leaves. Then an evening visit: the
    controller lights the lamp dimly, someone turns it up from the app, the controller flashes it
    twice to say a limit was reached, the up button is pressed at its limit, and later the plug is
    switched on at the wall, which does not count as asking for it. The button's press from before
    the history began is reported again when the history starts."""
    states = [
        ("sensor.current_tod", "evening", at(2), b"\x10" * 16, None),
        ("input_boolean.den_auto", "on", at(2), b"\x11" * 16, None),
        ("light.den_lamp", "off", at(2), b"\x12" * 16, None),
        ("switch.den_plug", "off", at(2), b"\x13" * 16, None),
        ("sensor.unrelated", "42", at(2), b"\x14" * 16, None),
        ("binary_sensor.den_radar", "on", at(2, 59, 59), b"\x19" * 16, None),
        ("event.den_up", at(1, 50).isoformat(), at(2), b"\x1a" * 16, None),
        ("binary_sensor.den", "off", at(2, 30), b"\x18" * 16, None),
        ("binary_sensor.den", "on", at(3), b"\x15" * 16, None),
        ("scene.den_level_2", at(3, 0, 1).isoformat(), at(3, 0, 1), BY_SCENE, CONTROLLER),
        ("light.den_lamp", "on", at(3, 0, 2), BY_SCENE, CONTROLLER),
        ("light.den_lamp", "on", at(3, 10), BY_HAND, PERSON),
        ("light.den_lamp", "on", at(3, 12), BY_FLASH, CONTROLLER),
        ("event.den_up", at(3, 20).isoformat(), at(3, 20), b"\x1b" * 16, None),
        ("switch.den_plug", "on", at(3, 25), b"\x16" * 16, None),
        ("binary_sensor.den", "off", at(3, 30), b"\x17" * 16, None),
    ]
    calls = [
        (1, BY_SCENE, at(3, 0, 1), CONTROLLER, {"domain": "scene", "service": "turn_on", "service_data": {"entity_id": "scene.den_level_2"}}),
        (2, BY_SCENE, at(3, 0, 1), CONTROLLER, {"domain": "light", "service": "turn_on", "service_data": {"entity_id": "light.den_lamp", "brightness": 64, "color_temp_kelvin": 2700}}),
        (3, BY_HAND, at(3, 10), PERSON, {"domain": "light", "service": "turn_on", "service_data": {"entity_id": ["light.den_lamp"], "brightness_pct": 50}}),
        (5, BY_FLASH, at(3, 12), CONTROLLER, {"domain": "light", "service": "turn_on", "service_data": {"entity_id": "light.den_lamp", "rgb_color": [255, 200, 0], "brightness_pct": 100}}),
        (6, BY_FLASH, at(3, 12, 1), CONTROLLER, {"domain": "light", "service": "turn_on", "service_data": {"entity_id": "light.den_lamp", "rgb_color": [255, 200, 0], "brightness_pct": 100}}),
        (4, b"\x20" * 16, at(3), CONTROLLER, {"domain": "timer", "service": "start", "service_data": {"entity_id": "timer.den"}}),
    ]
    entity, state, when, context, user = zip(*states, strict=True)
    archive = Archive(tmp_path / "archive")
    archive.publish(
        DAY,
        {
            "states": pa.table(
                {
                    "entity_id": pa.array(entity),
                    "state": pa.array(state),
                    "last_updated": pa.array(when, STAMP),
                    "context_id": pa.array(context, pa.binary()),
                    "context_user_id": pa.array([account(u) for u in user], pa.binary()),
                    "context_parent_id": pa.array([None] * len(states), pa.binary()),
                }
            ),
        },
        completes="states",
    )
    archive.publish(
        DAY,
        {
            "events": pa.table(
                {
                    "event_type": pa.array(["call_service"] * len(calls) + ["call_service", "timer.started"]),
                    # The last call's data was too large for the recorder to keep.
                    "data_id": pa.array([c[0] for c in calls] + [99, 4], pa.int64()),
                    "context_id": pa.array([c[1] for c in calls] + [b"\x21" * 16, b"\x22" * 16], pa.binary()),
                    "time_fired": pa.array([c[2] for c in calls] + [at(3, 5), at(3)], STAMP),
                    "context_user_id": pa.array([account(c[3]) for c in calls] + [None, None], pa.binary()),
                }
            ),
            "event_data": pa.table(
                {
                    "data_id": pa.array([c[0] for c in calls], pa.int64()),
                    "shared_data": pa.array([json.dumps(c[4]) for c in calls]),
                }
            ),
        },
        completes="events",
    )
    return archive


def rebuilt(tmp_path):
    described = house(tmp_path)
    root = archive_with_one_visit(tmp_path).root
    calls = read_calls(root)
    timeline = read_timeline(root, described, calls, read_starts(root))
    found = list(visits(described, timeline, read_indications(described, calls)))
    return described, found, list(decisions(described, timeline, found))


def test_the_room_definition_file_describes_each_room(tmp_path):
    described = house(tmp_path)
    (den,) = described.rooms

    assert den.clear_delay == dt.timedelta(seconds=60)
    assert den.context == {"time_of_day": "sensor.current_tod", "auto_mode": "input_boolean.den_auto"}
    assert den.scene_levels()["scene.den_level_8"] == 8
    assert den.layout_at(at(3)) == 1
    assert "sensor.unrelated" not in den.entities()
    assert described.controller_accounts == {CONTROLLER}
    assert (den.sensors, den.stopped) == ({"radar": "binary_sensor.den_radar"}, "binary_sensor.den_stopped")
    assert described.nobody_home.grace == dt.timedelta(minutes=5)
    assert {"sensor.hall_button", "binary_sensor.front_door", "binary_sensor.den_radar", "event.den_up"} <= described.entities()
    assert (den.buttons, den.settings) == (("event.den_up",), ("input_boolean.den_auto",))
    assert described.deliberate_from == at(0) + dt.timedelta(days=1)


def test_lighting_calls_are_indexed_by_the_context_they_ran_in(tmp_path):
    calls = read_calls(archive_with_one_visit(tmp_path).root)

    assert set(calls) == {BY_SCENE, BY_HAND, BY_FLASH}
    (by_hand,) = calls[BY_HAND]
    assert (by_hand.domain, by_hand.entities, by_hand.brightness, by_hand.account) == (
        "light",
        {"light.den_lamp"},
        128,
        PERSON,
    )
    assert [(call.domain, call.brightness, call.tone) for call in calls[BY_SCENE]] == [("scene", None, None), ("light", 64, "2700K")]
    assert {call.colour for call in calls[BY_FLASH]} == {(255, 200, 0)}


def test_decisions_carry_the_brightness_each_call_asked_for(tmp_path):
    _, (visit,), (arrival, in_app, pressed) = rebuilt(tmp_path)

    assert (visit.start, visit.end) == (at(3), at(3, 30))
    assert (arrival.look, arrival.level) == ("light.den_lamp=on@64/2700K;switch.den_plug=off", 2)
    assert (in_app.kinds, in_app.look) == (("app",), "light.den_lamp=on@128/2700K;switch.den_plug=off")
    assert visit.exit_look == in_app.look
    assert visit.context == {"time_of_day": "evening", "auto_mode": "on"}


def test_a_button_counts_when_it_is_pressed_not_when_its_last_press_is_reported_again(tmp_path):
    _, _, (arrival, in_app, pressed) = rebuilt(tmp_path)

    assert (pressed.kinds, pressed.moment) == (("press",), at(3, 20))
    assert (pressed.look, pressed.ended_by) == (in_app.look, "left")
    assert not arrival.corrected


def test_a_visit_tells_who_changed_its_lights(tmp_path):
    _, (visit,), _ = rebuilt(tmp_path)

    assert visit.changes_by == {"controller": 1, "person": 1, "device": 1}


def test_a_visit_counts_each_indication_once_however_often_it_flashed(tmp_path):
    _, (visit,), _ = rebuilt(tmp_path)

    assert visit.indications == {"limit": 1}


def test_the_cause_of_a_change_follows_the_accounts_involved():
    controllers = frozenset({CONTROLLER})
    by_controller = [Call("scene", frozenset(), None, None, None, CONTROLLER, at(3))]
    by_person = [Call("light", frozenset(), None, None, None, PERSON, at(3))]
    by_nobody = [Call("light", frozenset(), None, None, None, None, at(3))]

    assert cause(by_controller, None, False, controllers) == "controller"
    assert cause(by_person, None, False, controllers) == "person"
    assert cause([], PERSON, False, controllers) == "person"
    assert cause(by_nobody, None, False, controllers) == "automation"
    assert cause([], None, True, controllers) == "automation"
    assert cause([], None, False, controllers) == "device"


def test_the_visits_table_holds_local_time_context_and_causes(tmp_path):
    described, found, _ = rebuilt(tmp_path)

    (row,) = to_table(described, found).to_pylist()

    assert row["room"] == "den"
    assert (row["local_hour"], row["weekday"]) == (22.0, 0)
    assert row["duration_s"] == 1800
    assert (row["stopped"], row["nobody_home"], row["seen_by"]) == (False, False, "radar")
    assert row["context_time_of_day"] == "evening"
    assert (row["changes_by_person"], row["changes_by_device"], row["changes_by_automation"]) == (1, 1, 0)
    assert row["indications_limit"] == 1
    assert row["sun_elevation"] is None


def test_the_decisions_table_holds_one_row_per_decision(tmp_path):
    described, _, made = rebuilt(tmp_path)

    arrival, in_app, pressed = decisions_table(described, made).to_pylist()

    assert [row["kinds"] for row in (arrival, in_app, pressed)] == ["arrival", "app", "press"]
    assert [row["chosen_by"] for row in (arrival, in_app, pressed)] == ["controller", "occupant", "occupant"]
    assert (arrival["stood_s"], arrival["ended_by"], arrival["corrected"]) == (600, "app", False)
    assert (arrival["level"], arrival["wanted_level"], arrival["before_level"]) == (2, 2, None)
    assert (in_app["into_stay_s"], in_app["local_hour"]) == (600, 22 + 10 / 60)
    assert in_app["stay"] == arrival["moment"] == at(3)
    assert (arrival["deliberate"], arrival["nobody_home"], arrival["dropped_out"]) == (False, False, False)
    assert not pressed["leaving"]
    assert arrival["context_auto_mode"] == "on"


def test_the_report_says_who_was_there_and_how_the_choices_fared(tmp_path):
    _, found, made = rebuilt(tmp_path)

    text = report(found, made)

    assert "den: 1 visits, 0 with the controller stopped on arrival, 0 while nobody was home" in text
    assert "seen by: radar 1" in text
    assert "by a person: 1, at its wall control: 0, at a fallback switch: 1" in text
    assert "indications: limit 1" in text
    assert "arrivals met with a choice: 1, of which the controller applied a level in 1; corrected within 2 minutes: 0" in text
    assert "later decisions: app 1, press 1" in text
    assert "adjustments by an occupant: 2, of which dimming on the way out: 0" in text


def test_what_held_before_the_history_begins_is_taken_only_from_what_the_rows_show():
    restart = [(at(4, 58), at(5, 10))]
    changes = [
        ("input_boolean.rewritten", at(5), "on", None),
        ("light.reconnecting", at(5), None, "device"),
        ("light.reconnecting", at(5, 1), "off", "device"),
        ("light.offline", at(5), None, "device"),
        ("light.offline", at(9), "on", "device"),
        ("input_boolean.seen_changing", at(6), "off", None),
        ("light.seen_changing", at(6), "on", "controller"),
    ]

    assert _standing_values(changes, restart) == {
        "input_boolean.rewritten": "on",
        "light.reconnecting": "off",
        "input_boolean.seen_changing": "on",
    }


def test_start_up_spans_run_from_the_stop_before_them():
    events = pa.table(
        {
            "event_type": pa.array(["homeassistant_stop", "homeassistant_start", "call_service", "homeassistant_start"]),
            "time_fired": pa.array([at(4, 58), at(5), at(6), at(8)], STAMP),
        }
    )
    archive = Archive(pathlib.Path(tempfile.mkdtemp()))
    archive.publish(DAY, {"events": events}, completes="events")

    assert read_starts(archive.root) == [(at(4, 58), at(5, 10)), (at(7, 58), at(8, 10))]


def test_a_visit_records_where_the_sun_was_when_the_house_has_a_location(tmp_path):
    path = tmp_path / "rooms.toml"
    path.write_text(ROOMS_TOML.replace('timezone = "America/New_York"', 'timezone = "America/New_York"\nlatitude = 40.7\nlongitude = -74.0'), encoding="utf-8")
    described = load(path)
    root = archive_with_one_visit(tmp_path).root
    calls = read_calls(root)
    timeline = read_timeline(root, described, calls, [])
    found = list(visits(described, timeline, read_indications(described, calls)))

    (row,) = to_table(described, found).to_pylist()
    arrival = decisions_table(described, list(decisions(described, timeline, found))).to_pylist()[0]

    assert row["sun_elevation"] < -40
    assert arrival["sun_elevation"] == row["sun_elevation"]


def test_a_calls_colour_becomes_a_short_tag():
    assert _tone({"color_temp_kelvin": 2202.4}) == "2202K"
    assert _tone({"color_temp": 370}) == "2703K"
    assert _tone({"hs_color": [41.114, 100]}) == "hs41,100"
    assert _tone({"xy_color": [0.5489, 0.4271]}) == "xy0.55,0.43"
    assert _tone({"rgb_color": [255, 200, 0]}) == "rgb255,200,0"
    assert _tone({"brightness": 64}) is None
