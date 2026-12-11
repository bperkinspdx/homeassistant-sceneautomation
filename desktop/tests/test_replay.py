import datetime as dt

from lighting_replay.predictors import clock, controller, inputs, label, nearest, previous
from lighting_replay.replay import replay, report

DAWN = dt.datetime(2026, 12, 1, 8, tzinfo=dt.UTC)


def visit(hours: float, slot: str, settled: int, *, entry: int | None = 3, tv: str | None = None, room: str = "den") -> dict:
    start = DAWN + dt.timedelta(hours=hours)
    return {
        "room": room,
        "layout": 0,
        "start": start,
        "end": start + dt.timedelta(minutes=10),
        "local_hour": (hours % 24),
        "weekday": 1,
        "entry_level": entry,
        "entry_look": f"look{entry}",
        "settled_level": settled,
        "settled_look": f"look{settled}",
        "context_time_of_day": slot,
        "context_tv": tv,
        "nobody_home": False,
        "stopped": False,
    }


def test_a_visits_inputs_name_its_context_and_what_came_before():
    first = visit(0, "day", 3)
    second = visit(1, "day", 5, tv="playing")

    assert "previous" not in inputs(first, None)
    assert inputs(second, first) == {
        "time_of_day": "day",
        "hour": "0",
        "weekend": "False",
        "tv": "playing",
        "previous": "3|look3",
        "since_previous": "1",
    }


def test_the_yardsticks_predict_from_earlier_visits_only():
    earlier = [visit(0, "day", 3), visit(1, "day", 3), visit(2, "evening", 5), visit(3, "day", 7)]
    now = visit(4, "evening", 5, entry=2)

    assert controller(earlier, now) == "2|look2"
    assert clock(earlier, now) == "5|look5"
    assert previous(earlier, now) == "7|look7"
    assert clock([], now) is None


def test_the_model_follows_the_context_that_matches_best():
    earlier = [visit(n, "evening", 5, tv="off") for n in range(6)] + [visit(6 + n, "evening", 2, tv="playing") for n in range(2)]
    watching = visit(9, "evening", 2, tv="playing")

    assert nearest(("time_of_day", "tv"))(earlier, watching) == "2|look2"
    assert nearest(("time_of_day",))(earlier, watching) == "5|look5"


def test_replay_scores_only_after_the_warm_up_and_only_where_the_controller_chose():
    visits = [
        visit(0, "day", 3),
        visit(1, "day", 3),
        visit(30, "day", 3, entry=None),
        visit(31, "day", 3),
        visit(32, "day", 5, entry=3),
    ]

    scores = replay(visits, {"controller": controller, "clock only": clock}, dt.timedelta(days=1))

    assert scores == {"den": {"controller": (1, 2), "clock only": (1, 2)}}
    assert label(visits[-1]) == "5|look5"


def test_the_report_has_a_column_per_room_and_one_for_all():
    text = report({"den": {"controller": (1, 2)}, "hall": {"controller": (3, 4)}}, ["controller"])

    assert text.splitlines()[0].split() == ["den", "hall", "all", "rooms"]
    assert text.splitlines()[1].split()[-3:] == ["2", "4", "6"]
    assert text.splitlines()[2].split()[-3:] == ["50%", "75%", "67%"]


def test_the_suns_height_and_side_become_inputs_when_known():
    low_morning_sun = visit(0, "morning", 3) | {"sun_elevation": 4.0, "sun_azimuth": 120.0}

    found = inputs(low_morning_sun, None)

    assert (found["sun"], found["sun_side"]) == ("2", "east")
    assert "sun" not in inputs(visit(0, "morning", 3), None)


def test_replay_can_score_only_the_visits_someone_changed():
    visits = [visit(0, "day", 3), visit(30, "day", 3) | {"corrected": False}, visit(31, "day", 5) | {"corrected": True}]

    scores = replay(visits, {"clock only": clock}, dt.timedelta(days=1), lambda v: v["corrected"])

    assert scores == {"den": {"clock only": (0, 1)}}


def test_detections_in_an_empty_house_and_arrivals_with_the_controller_stopped_teach_nothing():
    visits = [
        visit(0, "day", 3),
        visit(25, "day", 7) | {"nobody_home": True},
        visit(26, "day", 7) | {"stopped": True},
        visit(30, "day", 3),
    ]

    scores = replay(visits, {"previous visit": previous}, dt.timedelta(days=1))

    assert scores == {"den": {"previous visit": (1, 1)}}
