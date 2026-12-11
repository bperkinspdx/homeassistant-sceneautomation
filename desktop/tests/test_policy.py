from lighting_replay.policy import arrival_choices, derive, ladder, report, teaches, with_known_lights

OFF = "light.lamp=off;light.table=off"
DIM = "light.lamp=on@64;light.table=off"
LAMP = "light.lamp=on;light.table=off"
BOTH = "light.lamp=on;light.table=on"


def decision(wanted: str, *, slot: str = "day", kinds: str = "arrival", stood: float = 600.0, corrected: bool = False, **changes) -> dict:
    return {
        "room": "den",
        "layout": 1,
        "kinds": kinds,
        "chosen_by": "controller" if kinds == "arrival" else "occupant",
        "wanted_look": wanted,
        "stood_s": stood,
        "corrected": corrected,
        "leaving": False,
        "nobody_home": False,
        "context_time_of_day": slot,
    } | changes


def test_a_rooms_looks_run_from_darkest_to_brightest():
    decisions = [decision(BOTH)] * 3 + [decision(DIM)] * 4 + [decision(LAMP)] * 3

    looks, passing = ladder(decisions)

    assert [look.text for look in looks] == [OFF, DIM, LAMP, BOTH]
    assert [round(look.brightness, 2) for look in looks] == [0.0, 0.25, 1.0, 2.0]
    assert passing == 0


def test_a_passing_arrangement_is_not_one_of_the_rooms_looks_unless_it_stood_for_long():
    often = [decision(LAMP)] * 3
    once = [decision(DIM)]
    once_for_two_hours = [decision(BOTH, stood=7200.0)]

    looks, passing = ladder(often + once + once_for_two_hours)

    assert [look.text for look in looks] == [OFF, LAMP, BOTH]
    assert passing == 1


def test_time_under_a_look_that_was_then_corrected_does_not_count_for_what_was_wanted():
    (off, lamp), _ = ladder([decision(LAMP, stood=30.0, corrected=True)] * 3)

    assert (lamp.wanted, lamp.stood_s) == (3, 0.0)


def test_only_lighting_somebody_wanted_while_there_teaches():
    assert teaches(decision(LAMP))
    assert teaches(decision(LAMP, chosen_by="nobody", corrected=True))
    assert not teaches(decision(LAMP, chosen_by="nobody"))
    assert not teaches(decision(OFF, kinds="press", leaving=True))
    assert not teaches(decision(LAMP, nobody_home=True))


def test_a_light_never_within_reach_is_left_out_of_the_looks_and_a_passing_gap_leaves_the_decision_out():
    decisions = [
        decision("light.lamp=on;light.table=off;light.printer=?"),
        decision("light.lamp=?;light.table=off;light.printer=?"),
        decision("light.lamp=off;light.table=off;light.printer=?"),
    ]

    known, never_known = with_known_lights(decisions)

    assert never_known == ["light.printer"]
    assert [d["wanted_look"] for d in known] == [LAMP, OFF]


def test_arrival_takes_the_look_most_wanted_in_the_slot_and_the_brighter_of_two_wanted_equally():
    decisions = [decision(LAMP)] * 3 + [decision(BOTH, slot="evening")] * 3 + [decision(LAMP, slot="evening")] * 3
    decisions += [decision(BOTH, kinds="press")] * 9
    looks, _ = ladder(decisions)

    assert arrival_choices(decisions, looks) == {"day": 1, "evening": 2}


def test_the_policy_covers_each_rooms_present_layout_only():
    decisions = [decision(LAMP)] * 3 + [decision(BOTH, layout=0)] * 5 + [decision(BOTH, room="hall")] * 3

    policy = derive(decisions, {"den": 1, "hall": 1, "attic": 0})

    den = policy["rooms"]["den"]
    assert (den["layout"], den["decisions"], den["arrival"]) == (1, 3, {"day": 1})
    assert [look["lights"] for look in den["looks"]] == [{"light.lamp": "off", "light.table": "off"}, {"light.lamp": "on", "light.table": "off"}]
    assert policy["rooms"]["attic"] == {"layout": 0, "decisions": 0, "passing_looks": 0, "lights_never_known": [], "looks": [], "arrival": {}}
    text = report(policy)
    assert "den (layout 1): 2 looks from 3 decisions" in text
    assert "1: lamp" in text and "on arrival in: day" in text


def test_a_looks_brightness_ignores_its_colour():
    (off, warm), _ = ladder([decision("light.lamp=on@128/2202K;light.table=off")] * 3)

    assert round(warm.brightness, 2) == 0.5
    (off, plain), _ = ladder([decision("light.lamp=on/2700K;light.table=off")] * 3)
    assert plain.brightness == 1.0
