# Scene Automation

Lighting for Home Assistant that is chosen from what the household turned out to want, instead of
from levels and schedules written by hand.

There are three parts:

- `custom_components/scene_automation` is the Home Assistant integration.
- `desktop` holds the tools that run on an ordinary computer: an archive of Home Assistant's
  history, the tables built from it, the replay that scores a policy against the past, and the
  step that derives each room's looks and policy. See [desktop/README.md](desktop/README.md).
- `frontend` holds two dashboard cards: one for marking zones in a room whose radar reports where
  each person is, and one for answering the questions Home Assistant puts on a phone.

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

The desktop tools read these events back as the `watched` table and report, per room, how often the
room showed the policy's look and what the occupant did when it did not.

### Setting it up

Copy `custom_components/scene_automation` into the configuration directory, restart Home Assistant,
and add the integration. It asks for two files, relative to the configuration directory:

- the room definitions, a TOML file described in [desktop/README.md](desktop/README.md);
- the policy, the JSON file written by `python -m lighting_replay.policy`.

Reload the integration after either file changes.

## Marking zones

A radar that reports each person's position can tell the sink from the table, but only once
someone has said where those are. `frontend/zone-marker-card.js` is a dashboard card for saying so
on the spot: it draws the radar's view from above with a dot for each person it sees right now, so
a zone is marked by standing in it.

- Tap a zone's name, move about the way that spot is normally used, tap Done. The zone is the
  outline of where the radar placed you, with a little room to spare.
- Or drag a box on the map. Either kind can be moved by its middle and reshaped by its corners.
- Turn or flip the map until it matches the room as you see it. Zones are kept in the radar's own
  coordinates and unit whichever way the map is turned.
- A zone fills in while someone stands in it, which is the check that it is in the right place.

Work in progress is kept with the signed-in user, so it follows them from a phone to a desk. Save
fires a `scene_automation_zones_saved` event carrying `room`, `unit`, and `zones`, each zone a
`name` and its corner `points`.

To use it, copy the file into `www/scene-automation/` in the configuration directory, add
`/local/scene-automation/zone-marker-card.js` to the dashboard resources as a JavaScript module,
and add the card to a view:

```yaml
type: custom:scene-automation-zone-marker
room: kitchen
targets:
  - x: sensor.kitchen_radar_target_1_x
    y: sensor.kitchen_radar_target_1_y
    active: binary_sensor.kitchen_radar_target_1_active
  - x: sensor.kitchen_radar_target_2_x
    y: sensor.kitchen_radar_target_2_y
    active: binary_sensor.kitchen_radar_target_2_active
```

`active` is optional; without it a target at 0, 0 counts as absent. `title`, `names` (the zone
names offered), `width`, `depth` and `unit` are optional too: the unit comes from the first
target's `x` entity, and the map defaults to 25 by 20 feet.

The card's geometry has tests: `node --test` in `frontend`.

## Answering questions

What the household says when asked is the nearest thing to ground truth the tables have, and a
notification is a poor place to say it: it is gone in minutes, it shows three buttons at most, and
an answer cannot be taken back. `frontend/questions-card.js` is a dashboard card that lists every
question put on the phone, newest first, in two parts: those still to answer, and those answered.

- A question is answered by tapping one of its answers or typing another, days later if need be.
- An answer can be changed or removed. The newest answer is the one a question has.
- Each question says what became of its notification: still on the phone, not answered, swiped
  away, or when and where it was answered.
- Opened with `?ask=<ask_id>` in the address, the card scrolls to that question and outlines it, so
  a notification that links to the page lands on its own question.

The card reads the history of one sensor and calls one script, both of which the configuration
provides.

The sensor holds one event per state: its state is the moment of the event, and its attributes are
`event` (`asked` or `answered`), `ask_id`, and for a question `title`, `message`, `choices`,
`minutes`, `question` and `experiment`, or for what became of it `outcome` (`answered`, `retracted`,
`dismissed`, `no_answer`), `answer` and `source` (`phone` or `page`). A sensor that copies two
events does it:

```yaml
template:
  - triggers:
      - trigger: event
        event_type:
          - phone_question_asked
          - phone_question_answered
    sensor:
      - name: Phone Question Log
        unique_id: phone_question_log
        state: "{{ trigger.event.time_fired.isoformat() }}"
        attributes:
          event: "{{ trigger.event.event_type | replace('phone_question_', '') }}"
          ask_id: "{{ trigger.event.data.get('ask_id') }}"
          title: "{{ trigger.event.data.get('title') }}"
          message: "{{ trigger.event.data.get('message') }}"
          choices: "{{ trigger.event.data.get('options') }}"
          minutes: "{{ trigger.event.data.get('minutes') }}"
          question: "{{ trigger.event.data.get('question') }}"
          experiment: "{{ trigger.event.data.get('experiment') }}"
          outcome: "{{ trigger.event.data.get('outcome') }}"
          answer: "{{ trigger.event.data.get('answer') }}"
          source: "{{ trigger.event.data.get('source') }}"
```

The script is called with `ask_id`, the `question` and `experiment` the question was asked with, and
`answer`; without `answer` it removes the answer the question had. It fires the
`phone_question_answered` event that the sensor then copies, which is how the answer comes to show
on the card.

To use it, copy the file into `www/scene-automation/` in the configuration directory, add
`/local/scene-automation/questions-card.js` to the dashboard resources as a JavaScript module, and
add the card to a view:

```yaml
type: custom:scene-automation-questions
entity: sensor.phone_question_log
script: script.answer_phone_question
```

`title` and `days` (how far back the card reads to begin with, 14 unless set) are optional.

How the card reads questions out of the events has tests, run with the other card's.
