"""Where the sun is, from the time and a place on Earth."""

from __future__ import annotations

import datetime as dt
import math

_J2000 = 2451545.0


def position(when: dt.datetime, latitude: float, longitude: float) -> tuple[float, float]:
    """The sun's elevation above the horizon and its azimuth clockwise from north, in degrees.

    Uses the low-precision solar coordinates of the Astronomical Almanac, good to a fraction of a
    degree for decades around the year 2000, which is finer than lighting needs.
    """
    days = when.timestamp() / 86400.0 + 2440587.5 - _J2000
    mean_longitude = (280.460 + 0.9856474 * days) % 360
    mean_anomaly = math.radians((357.528 + 0.9856003 * days) % 360)
    ecliptic_longitude = math.radians(
        mean_longitude + 1.915 * math.sin(mean_anomaly) + 0.020 * math.sin(2 * mean_anomaly)
    )
    obliquity = math.radians(23.439 - 0.0000004 * days)
    right_ascension = math.atan2(math.cos(obliquity) * math.sin(ecliptic_longitude), math.cos(ecliptic_longitude))
    declination = math.asin(math.sin(obliquity) * math.sin(ecliptic_longitude))

    sidereal_hours = (18.697374558 + 24.06570982441908 * days) % 24
    hour_angle = math.radians((sidereal_hours * 15 + longitude) % 360) - right_ascension
    phi = math.radians(latitude)

    elevation = math.asin(
        math.sin(phi) * math.sin(declination) + math.cos(phi) * math.cos(declination) * math.cos(hour_angle)
    )
    from_south = math.atan2(
        math.sin(hour_angle), math.cos(hour_angle) * math.sin(phi) - math.tan(declination) * math.cos(phi)
    )
    return math.degrees(elevation), (math.degrees(from_south) + 180) % 360
