import datetime as dt
import json

import pyarrow as pa

from ha_history.store import Archive
from lighting_data.build import (
    Call,
    _standing_values,
    cause,
    read_calls,
    read_indications,
    read_timeline,
    report,
    to_table,
)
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

[context]
time_of_day = "sensor.current_tod"

[indications]
limit = [255, 200, 0]

[rooms.den]
indicator = "light.den_lamp"
occupancy = "binary_sensor.den"
clear_delay_seconds = 60
level_scenes = "scene.den_level_{{}}"
layout_changes = ["2026-11-01T00:00:00+00:00"]
lights = ["light.den_lamp", "switch.den_plug"]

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
    """An evening visit: the controller lights the lamp dimly, someone turns it up from the app, the
    controller flashes it twice to say a limit was reached, and later the plug is switched on at the
    wall, which does not count as asking for it."""
    states = [
        ("sensor.current_tod", "evening", None, at(2), b"\x10" * 16, None),
        ("input_boolean.den_auto", "on", None, at(2), b"\x11" * 16, None),
        ("light.den_lamp", "off", None, at(2), b"\x12" * 16, None),
        ("switch.den_plug", "off", None, at(2), b"\x13" * 16, None),
        ("sensor.unrelated", "42", None, at(2), b"\x14" * 16, None),
        ("binary_sensor.den", "on", 10, at(3), b"\x15" * 16, None),
        ("scene.den_level_2", at(3, 0, 1).isoformat(), 11, at(3, 0, 1), BY_SCENE, CONTROLLER),
        ("light.den_lamp", "on", 12, at(3, 0, 2), BY_SCENE, CONTROLLER),
        ("light.den_lamp", "on", 13, at(3, 10), BY_HAND, PERSON),
        ("light.den_lamp", "on", 16, at(3, 12), BY_FLASH, CONTROLLER),
        ("switch.den_plug", "on", 14, at(3, 25), b"\x16" * 16, None),
        ("binary_sensor.den", "off", 15, at(3, 30), b"\x17" * 16, None),
    ]
    calls = [
        (1, BY_SCENE, at(3, 0, 1), CONTROLLER, {"domain": "scene", "service": "turn_on", "service_data": {"entity_id": "scene.den_level_2"}}),
        (2, BY_SCENE, at(3, 0, 1), CONTROLLER, {"domain": "light", "service": "turn_on", "service_data": {"entity_id": "light.den_lamp", "brightness": 64}}),
        (3, BY_HAND, at(3, 10), PERSON, {"domain": "light", "service": "turn_on", "service_data": {"entity_id": ["light.den_lamp"], "brightness_pct": 50}}),
        (5, BY_FLASH, at(3, 12), CONTROLLER, {"domain": "light", "service": "turn_on", "service_data": {"entity_id": "light.den_lamp", "rgb_color": [255, 200, 0], "brightness_pct": 100}}),
        (6, BY_FLASH, at(3, 12, 1), CONTROLLER, {"domain": "light", "service": "turn_on", "service_data": {"entity_id": "light.den_lamp", "rgb_color": [255, 200, 0], "brightness_pct": 100}}),
        (4, b"\x20" * 16, at(3), CONTROLLER, {"domain": "timer", "service": "start", "service_data": {"entity_id": "timer.den"}}),
    ]
    entity, state, old_state_id, when, context, user = zip(*states, strict=True)
    archive = Archive(tmp_path / "archive")
    archive.publish(
        DAY,
        {
            "states": pa.table(
                {
                    "entity_id": pa.array(entity),
                    "state": pa.array(state),
                    "old_state_id": pa.array(old_state_id, pa.int64()),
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
    return described, list(visits(described, read_timeline(root, described, calls), read_indications(described, calls)))


def test_the_room_definition_file_describes_each_room(tmp_path):
    described = house(tmp_path)
    (den,) = described.rooms

    assert den.clear_delay == dt.timedelta(seconds=60)
    assert den.context == {"time_of_day": "sensor.current_tod", "auto_mode": "input_boolean.den_auto"}
    assert den.scene_levels()["scene.den_level_8"] == 8
    assert den.layout_at(at(3)) == 1
    assert "sensor.unrelated" not in den.entities()
    assert described.controller_accounts == {CONTROLLER}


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
    assert [(call.domain, call.brightness) for call in calls[BY_SCENE]] == [("scene", None), ("light", 64)]
    assert {call.colour for call in calls[BY_FLASH]} == {(255, 200, 0)}


def test_a_visit_carries_the_brightness_each_call_asked_for(tmp_path):
    _, (visit,) = rebuilt(tmp_path)

    assert (visit.start, visit.end) == (at(3), at(3, 30))
    assert visit.entry_look == "light.den_lamp=on@64;switch.den_plug=off"
    assert visit.settled_look == "light.den_lamp=on@128;switch.den_plug=off"
    assert visit.exit_look == "light.den_lamp=on@128;switch.den_plug=off"
    assert (visit.entry_level, visit.settled_level) == (2, 2)
    assert visit.context == {"time_of_day": "evening", "auto_mode": "on"}


def test_a_visit_tells_who_changed_its_lights(tmp_path):
    _, (visit,) = rebuilt(tmp_path)

    assert visit.changes_by == {"controller": 1, "person": 1, "device": 1}


def test_a_visit_counts_each_indication_once_however_often_it_flashed(tmp_path):
    _, (visit,) = rebuilt(tmp_path)

    assert visit.indications == {"limit": 1}


def test_the_cause_of_a_change_follows_the_accounts_involved():
    controllers = frozenset({CONTROLLER})
    by_controller = [Call("scene", frozenset(), None, None, CONTROLLER, at(3))]
    by_person = [Call("light", frozenset(), None, None, PERSON, at(3))]
    by_nobody = [Call("light", frozenset(), None, None, None, at(3))]

    assert cause(by_controller, None, False, controllers) == "controller"
    assert cause(by_person, None, False, controllers) == "person"
    assert cause([], PERSON, False, controllers) == "person"
    assert cause(by_nobody, None, False, controllers) == "automation"
    assert cause([], None, True, controllers) == "automation"
    assert cause([], None, False, controllers) == "device"


def test_the_visits_table_holds_local_time_context_and_causes(tmp_path):
    described, found = rebuilt(tmp_path)

    (row,) = to_table(described, found).to_pylist()

    assert row["room"] == "den"
    assert (row["local_hour"], row["weekday"]) == (22.0, 0)
    assert row["duration_s"] == 1800
    assert row["context_time_of_day"] == "evening"
    assert row["corrected"] is True
    assert (row["changes_by_person"], row["changes_by_device"], row["changes_by_automation"]) == (1, 1, 0)
    assert row["indications_limit"] == 1
    assert row["sun_elevation"] is None


def test_the_report_scores_the_controllers_choices(tmp_path):
    _, found = rebuilt(tmp_path)

    text = report(found)

    assert "den: 1 visits, 1 with a controller choice" in text
    assert "by a person: 1, at its wall control: 0, at a fallback switch: 1" in text
    assert "indications: limit 1" in text
    assert "choice kept: 0%" in text
    assert "evening" in text


def test_a_value_that_opens_a_run_also_stands_for_the_time_before():
    changes = [
        ("input_boolean.auto", at(5), "on", True, None),
        ("light.lamp", at(5), None, True, "device"),
        ("light.lamp", at(5, 1), "off", False, "device"),
        ("light.other", at(6), "on", False, "device"),
        ("light.offline", at(5), None, True, "device"),
        ("light.offline", at(9), "on", False, "device"),
    ]

    assert _standing_values(changes) == {"input_boolean.auto": "on", "light.lamp": "off"}


def test_a_light_with_its_own_wall_control_is_set_by_switching_it_there(tmp_path):
    path = tmp_path / "rooms.toml"
    path.write_text(ROOMS_TOML.replace("lights = [", 'own_controls = ["switch.den_plug"]\nlights = ['), encoding="utf-8")
    described = load(path)
    root = archive_with_one_visit(tmp_path).root

    calls = read_calls(root)

    (visit,) = visits(described, read_timeline(root, described, calls), read_indications(described, calls))

    assert visit.exit_look == "light.den_lamp=on@128;switch.den_plug=on"
    assert visit.changes_by == {"controller": 1, "person": 1, "wall": 1}


def test_a_visit_records_where_the_sun_was_when_the_house_has_a_location(tmp_path):
    path = tmp_path / "rooms.toml"
    path.write_text(ROOMS_TOML.replace('timezone = "America/New_York"', 'timezone = "America/New_York"\nlatitude = 40.7\nlongitude = -74.0'), encoding="utf-8")
    described = load(path)
    root = archive_with_one_visit(tmp_path).root
    calls = read_calls(root)
    found = list(visits(described, read_timeline(root, described, calls), read_indications(described, calls)))

    (row,) = to_table(described, found).to_pylist()

    assert row["sun_elevation"] < -40
