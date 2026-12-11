import datetime as dt

from lighting_replay.predictors import clock, controller, inputs, label, nearest, previous
from lighting_replay.replay import replay, report

DAWN = dt.datetime(2026, 12, 1, 8, tzinfo=dt.UTC)


def decision(
    hours: float,
    slot: str,
    wanted: int,
    *,
    chosen: int | None = 3,
    tv: str | None = None,
    room: str = "den",
    kinds: str = "arrival",
) -> dict:
    """A decision at which `chosen` was applied and `wanted` turned out to be right."""
    return {
        "room": room,
        "layout": 0,
        "moment": DAWN + dt.timedelta(hours=hours),
        "stood_s": 600.0,
        "local_hour": hours % 24,
        "weekday": 1,
        "kinds": kinds,
        "chosen_by": "nobody" if chosen is None else "controller" if kinds == "arrival" else "occupant",
        "level": chosen,
        "look": f"look{chosen}",
        "wanted_level": wanted,
        "wanted_look": f"look{wanted}",
        "corrected": chosen is not None and wanted != chosen,
        "leaving": False,
        "nobody_home": False,
        "context_time_of_day": slot,
        "context_tv": tv,
    }


def test_a_decisions_inputs_name_its_context_and_what_came_before():
    first = decision(0, "day", 3)
    second = decision(1, "day", 5, tv="playing")

    assert "previous" not in inputs(first, None)
    assert inputs(second, first) == {
        "time_of_day": "day",
        "hour": "0",
        "weekend": "False",
        "tv": "playing",
        "previous": "3|look3",
        "since_previous": "1",
    }


def test_the_yardsticks_predict_from_earlier_decisions_only():
    earlier = [decision(0, "day", 3), decision(1, "day", 3), decision(2, "evening", 5), decision(3, "day", 7)]
    now = decision(4, "evening", 5, chosen=2)

    assert controller(earlier, now) == "2|look2"
    assert clock(earlier, now) == "5|look5"
    assert previous(earlier, now) == "7|look7"
    assert clock([], now) is None


def test_the_model_follows_the_context_that_matches_best():
    earlier = [decision(n, "evening", 5, tv="off") for n in range(6)]
    earlier += [decision(6 + n, "evening", 2, tv="playing") for n in range(2)]
    watching = decision(9, "evening", 2, tv="playing")

    assert nearest(("time_of_day", "tv"))(earlier, watching) == "2|look2"
    assert nearest(("time_of_day",))(earlier, watching) == "5|look5"


def test_replay_scores_only_after_the_warm_up_and_only_where_the_controller_chose():
    decisions = [
        decision(0, "day", 3),
        decision(1, "day", 3),
        decision(30, "day", 3, chosen=None),
        decision(31, "day", 3),
        decision(32, "day", 5, chosen=3),
    ]

    scores = replay(decisions, {"controller": controller, "clock only": clock}, dt.timedelta(days=1))

    assert scores == {"den": {"controller": (1, 2), "clock only": (1, 2)}}
    assert label(decisions[-1]) == "5|look5"


def test_what_an_occupant_set_later_in_a_stay_is_learned_from_but_not_scored():
    decisions = [
        decision(0, "day", 3),
        decision(0.5, "day", 7, chosen=7, kinds="press"),
        decision(30, "day", 7),
    ]

    scores = replay(decisions, {"previous decision": previous}, dt.timedelta(days=1))

    assert scores == {"den": {"previous decision": (1, 1)}}


def test_lighting_nobody_chose_teaches_nothing_unless_someone_then_corrected_it():
    left_as_it_was = decision(1, "day", 7, chosen=None, kinds="tv")
    corrected = decision(2, "day", 5, chosen=None, kinds="tv") | {"corrected": True}
    asked = decision(30, "day", 3)

    untaught = replay([decision(0, "day", 3), left_as_it_was, asked], {"previous decision": previous}, dt.timedelta(days=1))
    taught = replay([decision(0, "day", 3), corrected, asked], {"previous decision": previous}, dt.timedelta(days=1))

    assert untaught == {"den": {"previous decision": (1, 1)}}
    assert taught == {"den": {"previous decision": (0, 1)}}


def test_the_report_has_a_column_per_room_and_one_for_all():
    text = report({"den": {"controller": (1, 2)}, "hall": {"controller": (3, 4)}}, ["controller"])

    assert text.splitlines()[0].split() == ["den", "hall", "all", "rooms"]
    assert text.splitlines()[1].split()[-3:] == ["2", "4", "6"]
    assert text.splitlines()[2].split()[-3:] == ["50%", "75%", "67%"]
    assert report({}, ["controller"]) == "nothing to score"


def test_the_suns_height_and_side_become_inputs_when_known():
    low_morning_sun = decision(0, "morning", 3) | {"sun_elevation": 4.0, "sun_azimuth": 120.0}

    found = inputs(low_morning_sun, None)

    assert (found["sun"], found["sun_side"]) == ("2", "east")
    assert "sun" not in inputs(decision(0, "morning", 3), None)


def test_replay_can_score_only_the_arrivals_someone_corrected():
    decisions = [decision(0, "day", 3), decision(30, "day", 3), decision(31, "day", 5)]

    scores = replay(decisions, {"clock only": clock}, dt.timedelta(days=1), lambda d: d["corrected"])

    assert scores == {"den": {"clock only": (0, 1)}}


def test_detections_in_an_empty_house_and_dimming_on_the_way_out_teach_nothing():
    decisions = [
        decision(0, "day", 3),
        decision(25, "day", 7) | {"nobody_home": True},
        decision(26, "day", 0, chosen=0, kinds="press") | {"leaving": True},
        decision(30, "day", 3),
    ]

    scores = replay(decisions, {"previous decision": previous}, dt.timedelta(days=1))

    assert scores == {"den": {"previous decision": (1, 1)}}
