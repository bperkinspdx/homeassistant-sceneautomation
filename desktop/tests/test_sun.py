import datetime as dt

import pytest

from lighting_data.sun import position


def utc(*parts: int) -> dt.datetime:
    return dt.datetime(*parts, tzinfo=dt.UTC)


def test_the_sun_is_overhead_at_noon_on_the_equator_at_an_equinox():
    elevation, _ = position(utc(2026, 3, 20, 12, 7), latitude=0, longitude=0)

    assert elevation > 89


def test_the_sun_is_under_the_horizon_at_night():
    elevation, _ = position(utc(2026, 3, 20, 0, 7), latitude=0, longitude=0)

    assert elevation < -89


def test_the_sun_rises_in_the_east_and_sets_in_the_west():
    _, morning = position(utc(2026, 3, 20, 7), latitude=0, longitude=0)
    _, evening = position(utc(2026, 3, 20, 17), latitude=0, longitude=0)

    assert morning == pytest.approx(90, abs=2)
    assert evening == pytest.approx(270, abs=2)


def test_a_winter_noon_far_north_is_low_in_the_south():
    elevation, azimuth = position(utc(2026, 12, 21, 12), latitude=60, longitude=0)

    assert elevation == pytest.approx(6.6, abs=0.5)
    assert azimuth == pytest.approx(180, abs=2)
