# Scene Automation

Lighting for Home Assistant that is chosen from what the household turned out to want, instead of
from levels and schedules written by hand.

There are two parts:

- `custom_components/scene_automation` is the Home Assistant integration.
- `desktop` holds the tools that run on an ordinary computer: an archive of Home Assistant's
  history, the tables built from it, the replay that scores a policy against the past, and the
  step that derives each room's looks and policy. See [desktop/README.md](desktop/README.md).

## The integration

At this stage the integration only watches. It changes no light.

When someone arrives in a room, it waits fifteen seconds for the lighting to settle, reads what each
of the room's lights is doing, and fires a `scene_automation_decision` event:

| Field | Meaning |
|---|---|
| `room`, `kind`, `moment` | which room, `arrival`, and when |
| `slot` | the time-of-day slot at that moment |
| `look` | each of the room's lights as `off`, `on@<brightness>/<colour>` or `?` when out of reach |
| `would_choose`, `policy_look` | the look the policy names for that slot, and its place among the room's looks |
| `agrees` | whether the room shows that look, or nothing when a light is out of reach or the policy has no choice |

Someone who walks into a room whose automation is switched off is not met with a choice, so no event
is fired for them. An absence shorter than the room's clear delay is not a new arrival.

### Setting it up

Copy `custom_components/scene_automation` into the configuration directory, restart Home Assistant,
and add the integration. It asks for two files, relative to the configuration directory:

- the room definitions, a TOML file described in [desktop/README.md](desktop/README.md);
- the policy, the JSON file written by `python -m lighting_replay.policy`.

Reload the integration after either file changes.
