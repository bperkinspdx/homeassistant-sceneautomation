import datetime as dt
import json

from custom_components.scene_automation import looks
from custom_components.scene_automation.policy import load as load_policy
from custom_components.scene_automation.rooms import load as load_rooms
from custom_components.scene_automation.stays import Stays

MIDNIGHT = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
FIVE_MINUTES = dt.timedelta(minutes=5)


def at(minutes: float) -> dt.datetime:
    return MIDNIGHT + dt.timedelta(minutes=minutes)


def test_a_light_is_described_from_its_state_and_attributes():
    assert looks.describe("off", {}) == "off"
    assert looks.describe("on", {}) == "on"
    assert looks.describe("on", {"brightness": 127.5, "color_mode": "brightness"}) == "on@128"
    assert looks.describe("on", {"brightness": 254, "color_mode": "color_temp", "color_temp_kelvin": 2202}) == "on@254/2202K"
    assert looks.describe("on", {"brightness": 38, "color_mode": "hs", "hs_color": (41.114, 100.0)}) == "on@38/hs41,100"
    assert looks.describe("unavailable", {}) == looks.UNKNOWN
    assert looks.describe(None, {}) == looks.UNKNOWN


def test_a_light_shows_what_was_wanted_within_what_a_bulb_reports_back():
    assert looks.same_light("on@254/2202K", "on@251/2210K")
    assert not looks.same_light("on@254/2202K", "on@128/2202K")
    assert not looks.same_light("on@254/2202K", "on@254/4000K")
    assert not looks.same_light("on", "off")
    assert looks.same_light("off", "off")
    assert looks.same_light("on", "on@200")
    assert looks.same_light("on@64/xy0.55,0.43", "on@64/hs41,100")


def test_a_room_agrees_with_a_look_unless_a_light_differs_or_cannot_be_reached():
    wanted = {"light.lamp": "on@64/2700K", "light.table": "off"}

    assert looks.agrees(wanted, {"light.lamp": "on@66/2710K", "light.table": "off", "light.other": "on"}) is True
    assert looks.agrees(wanted, {"light.lamp": "on@66/2710K", "light.table": "on"}) is False
    assert looks.agrees(wanted, {"light.lamp": looks.UNKNOWN, "light.table": "off"}) is None
    assert looks.agrees(wanted, {"light.lamp": "on@64"}) is None


def test_a_short_absence_is_not_an_arrival():
    stays = Stays(FIVE_MINUTES)

    assert stays.arrived(True, at(0))
    assert not stays.arrived(True, at(1))
    assert not stays.arrived(False, at(10))
    assert not stays.arrived(True, at(12))
    assert not stays.arrived(False, at(20))
    assert stays.arrived(True, at(25))


def test_a_room_already_occupied_at_start_up_is_not_an_arrival():
    stays = Stays(FIVE_MINUTES, occupied=True)

    assert not stays.arrived(True, at(0))
    assert not stays.arrived(False, at(1))
    assert not stays.arrived(True, at(2))


def test_the_policy_names_a_look_for_each_slot_it_knows(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(
        json.dumps({"rooms": {"den": {"layout": 0, "looks": [{"lights": {"light.lamp": "off"}}, {"lights": {"light.lamp": "on@64/2700K"}}], "arrival": {"evening": 1}}}}),
        encoding="utf-8",
    )

    den = load_policy(path)["den"]

    assert den.on_arrival("evening") == 1
    assert den.looks[1] == {"light.lamp": "on@64/2700K"}
    assert den.on_arrival("night") is None and den.on_arrival(None) is None


def test_the_rooms_are_read_from_the_same_definitions_as_the_history(tmp_path):
    path = tmp_path / "rooms.toml"
    path.write_text(
        """
timezone = "Europe/London"

[context]
time_of_day = "sensor.current_tod"

[rooms.den]
occupancy = "binary_sensor.den"
clear_delay_seconds = 60
lights = ["light.lamp", "light.table"]
stopped = "binary_sensor.den_stopped"

[rooms.hall]
occupancy = "binary_sensor.hall"
clear_delay_seconds = 30
lights = ["light.hall"]
""",
        encoding="utf-8",
    )

    house = load_rooms(path)

    den, hall = house.rooms
    assert house.time_of_day == "sensor.current_tod"
    assert (den.name, den.occupancy, den.clear_delay, den.lights, den.stopped) == (
        "den",
        "binary_sensor.den",
        dt.timedelta(seconds=60),
        ("light.lamp", "light.table"),
        "binary_sensor.den_stopped",
    )
    assert hall.stopped is None
