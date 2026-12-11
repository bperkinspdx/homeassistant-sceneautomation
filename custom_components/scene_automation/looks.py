"""Looks: a room's lighting as one value per light, in the form the lighting history uses.

A light is `off`, `on`, `on@<brightness>` or `on@<brightness>/<colour>`, where the colour is a
colour temperature such as `2700K` or a colour such as `hs41,100`. A light that cannot be reached
is `?`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

UNKNOWN = "?"

# A bulb reports back slightly different numbers from the ones it was given.
_BRIGHTNESS_SLACK = 8
_KELVIN_SLACK = 100


def tone(attributes: Mapping[str, Any]) -> str | None:
    """The colour a light reports, as a short tag."""
    mode = attributes.get("color_mode")
    if mode == "color_temp" and attributes.get("color_temp_kelvin") is not None:
        return f"{round(attributes['color_temp_kelvin'])}K"
    if mode == "hs" and attributes.get("hs_color") is not None:
        hue, saturation = attributes["hs_color"]
        return f"hs{round(hue)},{round(saturation)}"
    if mode == "xy" and attributes.get("xy_color") is not None:
        x, y = attributes["xy_color"]
        return f"xy{x:.2f},{y:.2f}"
    if mode in ("rgb", "rgbw", "rgbww") and attributes.get("rgb_color") is not None:
        return "rgb" + ",".join(str(part) for part in attributes["rgb_color"])
    return None


def describe(state: str | None, attributes: Mapping[str, Any]) -> str:
    """One light's value from its state and attributes."""
    if state == "off":
        return "off"
    if state != "on":
        return UNKNOWN
    brightness, colour = attributes.get("brightness"), tone(attributes)
    return "on" + (f"@{round(brightness)}" if brightness is not None else "") + (f"/{colour}" if colour else "")


def _parts(value: str) -> tuple[bool, int | None, str | None]:
    """Whether the light is on, with its brightness and colour where stated."""
    if value == "off":
        return False, None, None
    setting, _, colour = value.partition("/")
    brightness = setting.partition("@")[2]
    return True, int(brightness) if brightness else None, colour or None


def same_light(wanted: str, seen: str) -> bool:
    """Whether a light shows what was wanted of it, within what a bulb reports back.

    Brightness and colour temperature are compared where both sides state them. Other colours are
    reported by bulbs in whichever form they keep them, so they are not compared.
    """
    wanted_on, wanted_brightness, wanted_colour = _parts(wanted)
    seen_on, seen_brightness, seen_colour = _parts(seen)
    if wanted_on != seen_on:
        return False
    if None not in (wanted_brightness, seen_brightness) and abs(wanted_brightness - seen_brightness) > _BRIGHTNESS_SLACK:
        return False
    if _is_kelvin(wanted_colour) and _is_kelvin(seen_colour):
        return abs(int(wanted_colour[:-1]) - int(seen_colour[:-1])) <= _KELVIN_SLACK
    return True


def _is_kelvin(colour: str | None) -> bool:
    return colour is not None and colour.endswith("K") and colour[:-1].isdigit()


def agrees(wanted: Mapping[str, str], seen: Mapping[str, str]) -> bool | None:
    """Whether a room shows the look wanted of it, or None when one of its lights cannot be reached."""
    if any(seen.get(light, UNKNOWN) == UNKNOWN for light in wanted):
        return None
    return all(same_light(value, seen[light]) for light, value in wanted.items())
