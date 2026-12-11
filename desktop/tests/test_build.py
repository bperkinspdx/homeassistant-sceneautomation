import datetime as dt

import pyarrow as pa

from ha_history.store import Archive
from lighting_data.build import _standing_values, read_timeline, report, to_table
from lighting_data.rooms import load
from lighting_data.visits import visits

DAY = dt.date(2026, 12, 1)
STAMP = pa.timestamp("us", tz="UTC")

ROOMS_TOML = """
timezone = "America/New_York"

[context]
time_of_day = "sensor.current_tod"

[rooms.den]
occupancy = "binary_sensor.den"
clear_delay_seconds = 60
level_scenes = "scene.den_level_{}"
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


def archive_with_one_visit(tmp_path) -> Archive:
    """An evening visit: the controller turns the lamp on and nobody touches it."""
    rows = [
        ("sensor.current_tod", "evening", None, at(2)),
        ("input_boolean.den_auto", "on", None, at(2)),
        ("light.den_lamp", "off", None, at(2)),
        ("switch.den_plug", "unavailable", None, at(2)),
        ("sensor.unrelated", "42", None, at(2)),
        ("binary_sensor.den", "on", 10, at(3)),
        ("scene.den_level_2", at(3, 0, 1).isoformat(), 11, at(3, 0, 1)),
        ("light.den_lamp", "on", 12, at(3, 0, 2)),
        ("binary_sensor.den", "off", 13, at(3, 30)),
    ]
    entity, state, old_state_id, when = zip(*rows, strict=True)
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
                }
            ),
        },
        completes="states",
    )
    return archive


def test_the_room_definition_file_describes_each_room(tmp_path):
    (den,) = house(tmp_path).rooms

    assert den.clear_delay == dt.timedelta(seconds=60)
    assert den.context == {"time_of_day": "sensor.current_tod", "auto_mode": "input_boolean.den_auto"}
    assert den.scene_levels()["scene.den_level_8"] == 8
    assert den.layout_at(at(3)) == 1
    assert "sensor.unrelated" not in den.entities()


def test_visits_are_rebuilt_from_the_archive(tmp_path):
    described = house(tmp_path)
    archive = archive_with_one_visit(tmp_path)

    (visit,) = visits(described, read_timeline(archive.root, described))

    assert (visit.start, visit.end) == (at(3), at(3, 30))
    assert visit.entry_look == visit.settled_look == "light.den_lamp=on;switch.den_plug=?"
    assert (visit.entry_level, visit.settled_level) == (2, 2)
    assert visit.context == {"time_of_day": "evening", "auto_mode": "on"}


def test_the_visits_table_holds_local_time_and_context_columns(tmp_path):
    described = house(tmp_path)
    found = list(visits(described, read_timeline(archive_with_one_visit(tmp_path).root, described)))

    (row,) = to_table(described, found).to_pylist()

    assert row["room"] == "den"
    assert (row["local_hour"], row["weekday"]) == (22.0, 0)
    assert row["duration_s"] == 1800
    assert row["context_time_of_day"] == "evening"
    assert row["corrected"] is False


def test_the_report_scores_the_controllers_choices(tmp_path):
    described = house(tmp_path)
    found = list(visits(described, read_timeline(archive_with_one_visit(tmp_path).root, described)))

    text = report(found)

    assert "den: 1 visits, 1 with a controller choice" in text
    assert "choice kept: 100%" in text
    assert "evening" in text


def test_a_value_that_opens_a_run_also_stands_for_the_time_before():
    changes = [
        ("input_boolean.auto", at(5), "on", True),
        ("light.lamp", at(5), None, True),
        ("light.lamp", at(5, 1), "off", False),
        ("light.other", at(6), "on", False),
        ("light.offline", at(5), None, True),
        ("light.offline", at(9), "on", False),
    ]

    assert _standing_values(changes) == {"input_boolean.auto": "on", "light.lamp": "off"}

