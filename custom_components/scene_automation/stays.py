"""Stays: telling someone arriving in a room from someone who was only briefly out of the sensor's sight."""

from __future__ import annotations

import datetime as dt


class Stays:
    """Follows one room's occupancy sensor.

    An absence shorter than the room's clear delay belongs to the same stay: the lights stay on
    across it, so nobody arrives to a fresh choice.
    """

    def __init__(self, clear_delay: dt.timedelta, occupied: bool = False) -> None:
        self._clear_delay = clear_delay
        self._occupied = occupied
        self._left: dt.datetime | None = None

    def arrived(self, occupied: bool, when: dt.datetime) -> bool:
        """Take the sensor's new reading and say whether it is someone arriving."""
        if occupied == self._occupied:
            return False
        self._occupied = occupied
        if not occupied:
            self._left = when
            return False
        return self._left is None or when - self._left >= self._clear_delay
