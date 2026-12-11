"""Scene Automation: lighting chosen from what the household turned out to want.

At this stage the integration only watches. When someone arrives in a room it reads the lighting
the room ended up with and fires an event that also says what its policy would have chosen, so the
two can be compared before the policy is trusted with any light.
"""

from __future__ import annotations

from pathlib import Path

from . import looks
from .const import CONF_POLICY_FILE, CONF_ROOMS_FILE, EVENT_DECISION, SETTLE_SECONDS
from .policy import load as load_policy
from .rooms import load as load_rooms
from .stays import Stays


async def async_setup_entry(hass, entry) -> bool:
    """Start watching the rooms named in the room definitions."""
    from homeassistant.core import callback
    from homeassistant.helpers.event import async_call_later, async_track_state_change_event

    house = await hass.async_add_executor_job(load_rooms, Path(hass.config.path(entry.data[CONF_ROOMS_FILE])))
    policy = await hass.async_add_executor_job(load_policy, Path(hass.config.path(entry.data[CONF_POLICY_FILE])))
    by_sensor = {room.occupancy: room for room in house.rooms}
    stays = {room.name: Stays(room.clear_delay, hass.states.is_state(room.occupancy, "on")) for room in house.rooms}
    waiting: set = set()

    def seen(room) -> dict[str, str]:
        found = {}
        for light in room.lights:
            state = hass.states.get(light)
            found[light] = looks.describe(state.state, state.attributes) if state else looks.UNKNOWN
        return found

    @callback
    def occupancy_changed(event) -> None:
        new = event.data["new_state"]
        if new is None or new.state not in ("on", "off"):
            return
        room = by_sensor[event.data["entity_id"]]
        if not stays[room.name].arrived(new.state == "on", new.last_changed):
            return
        # Someone who walks into a room whose automation is switched off is not met with a choice.
        if room.stopped and hass.states.is_state(room.stopped, "on"):
            return
        slot_state = hass.states.get(house.time_of_day) if house.time_of_day else None
        slot = slot_state.state if slot_state else None
        arrived = new.last_changed

        @callback
        def settled(_now) -> None:
            waiting.discard(cancel)
            lighting = seen(room)
            room_policy = policy.get(room.name)
            place = room_policy.on_arrival(slot) if room_policy else None
            would_choose = room_policy.looks[place] if place is not None else None
            hass.bus.async_fire(
                EVENT_DECISION,
                {
                    "room": room.name,
                    "kind": "arrival",
                    "moment": arrived.isoformat(),
                    "slot": slot,
                    "look": lighting,
                    "would_choose": would_choose,
                    "policy_look": place,
                    "agrees": looks.agrees(would_choose, lighting) if would_choose is not None else None,
                },
            )

        cancel = async_call_later(hass, SETTLE_SECONDS, settled)
        waiting.add(cancel)

    @callback
    def stop_waiting() -> None:
        for cancel in list(waiting):
            cancel()
        waiting.clear()

    entry.async_on_unload(async_track_state_change_event(hass, list(by_sensor), occupancy_changed))
    entry.async_on_unload(stop_waiting)
    return True


async def async_unload_entry(hass, entry) -> bool:
    """Stop watching; the listeners are removed with the entry."""
    return True
