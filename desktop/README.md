# Desktop side

The parts of this project that run on a desktop PC rather than inside Home Assistant. Home Assistant
only does the light work that must always be available; anything heavy runs here.

## History archive (`ha_history`)

Home Assistant's recorder trims raw numeric sensor readings after a month. The archive keeps
everything: once a day it copies each complete UTC day of recorder history into compressed Parquet
files, and never rewrites a day it has stored.

```
<root>/
  states/date=2026-12-01/states.parquet                       one row per state change, sorted by entity then time
  state_attributes/date=2026-12-01/state_attributes.parquet   the attribute JSON those rows point to (attributes_id)
  events/date=2026-12-01/events.parquet                       one row per recorder event, sorted by type then time
  event_data/date=2026-12-01/event_data.parquet               the event JSON those rows point to (data_id)
  logs/archive.log
```

Each top-level folder is one table, named after the recorder table it copies and partitioned by day,
so a Parquet reader can be pointed at the folder. Every day stands alone: its payload folder holds
each attribute or event-data row that day references. Times are UTC timestamps; context ids are the
recorder's 16-byte values.

### Setup

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

The archive reads the recorder database through a read-only login. Put that login's connection URL
(`postgresql://user:password@host:5432/homeassistant`) in `~/.config/ha/recorder_readonly_url`, or
pass another file with `--database-url-file`.

### Running

```powershell
.\.venv\Scripts\python.exe -m ha_history.archive --root F:\ha-history
```

A run archives every complete day the recorder still holds and the archive lacks, oldest first, and
exits non-zero if a day fails. Each day is checked against the recorder's own row count before it is
published. Running it again does nothing until another day completes, so a missed run is caught up by
the next one, as long as that happens before the recorder trims the day.

Nothing on the desktop notices a run that stops happening. Add
`--home-assistant http://homeassistant.local:8123 --progress-entity input_datetime.history_archive_last_day`
and each run writes the latest archived day to that date helper, using the access token in
`~/.config/ha/token`. An automation in Home Assistant can then warn when the date stops advancing.

### Reading

Any Parquet reader works. With DuckDB:

```sql
select entity_id, state, last_updated
from read_parquet('F:/ha-history/states/*/*.parquet', hive_partitioning = true)
where date = '2026-12-01' and entity_id = 'light.kitchen_sink_lights';
```

## Visits, decisions, answers and watched arrivals (`lighting_data`)

Rebuilds four tables from the archive: every stay in a room, every moment during those stays at
which the lighting was chosen, every question the household was asked on the phone, and every
arrival the integration watched. The second is what a lighting model is trained and scored on.

```powershell
.\.venv\Scripts\python.exe -m lighting_data.build --archive F:\ha-history --rooms rooms.toml --out tables
```

### `visits.parquet`

A stay starts when a room's occupancy sensor turns on and ends when it turns off; absences shorter
than the room's clear delay belong to the same stay. Each row holds:

| Column | Meaning |
|---|---|
| `room`, `layout` | the room, and which arrangement of its fixtures was in place |
| `start`, `end`, `duration_s`, `local_hour`, `weekday` | when, in UTC and in the house's time zone |
| `stopped` | whether the controller was leaving the room alone when the stay began, so nobody was met with a choice |
| `nobody_home` | whether the stay began while the house was empty, so whatever the sensors saw was not a person |
| `seen_by` | which of the room's named sensors detected something during the stay |
| `exit_look` | the lighting asked for when the stay ended |
| `changes_by_*` | how many light changes during the stay were made by the controller, by a person through Home Assistant, by another automation, at a wall control, and at a device's own switch |
| `indications_*` | how many times the controller flashed the room's indicator light during the stay, by meaning |
| `context_*` | the state on arrival of each context entity the room definition names |
| `sun_elevation`, `sun_azimuth` | where the sun was on arrival, when the room definitions give the house's `latitude` and `longitude` |

### `decisions.parquet`

Lighting is decided when someone arrives and whenever an occupant does something: presses a button,
changes a light in the app or at its wall control, or changes what is going on in the room, such as
switching the television on. Time passing, daylight and sensor readings are context for a decision,
never a reason for one. Actions less than fifteen seconds apart are one decision. Each row holds:

| Column | Meaning |
|---|---|
| `room`, `layout`, `stay` | the room, its arrangement of fixtures, and the start of the stay the decision belongs to |
| `moment`, `into_stay_s`, `local_hour`, `weekday` | when the decision was made |
| `kinds` | `arrival`, or what the occupant did: `press`, `app`, `wall`, or the name of an activity such as `tv`, joined by `+` |
| `changed` | what an activity became, such as `tv=playing` |
| `chosen_by` | `controller` for an arrival it lit, `occupant` for an adjustment, `nobody` when the lighting was left as it was |
| `before_look`, `before_level` | the lighting just before |
| `look`, `level` | the lighting once the decision had taken effect |
| `stood_s`, `ended_by` | how long that lighting stood, and what ended it: the next decision's kinds, `left`, or `controller` or `automation` changing the lighting by itself |
| `wanted_look`, `wanted_level`, `corrected` | the lighting the occupant turned out to want: what they changed it to within two minutes, otherwise what was chosen |
| `leaving` | whether this was someone dimming the lights and being gone within thirty seconds, which says nothing against the lighting the room had |
| `dropped_out` | whether a light the look asks for was unreachable while it stood, so the room was darker than the look says |
| `nobody_home` | whether the stay began while the house was empty |
| `deliberate` | whether the household was correcting lighting on purpose by then |
| `context_*`, `sun_elevation`, `sun_azimuth` | the context and the sun at the moment of decision |

Someone who walks into a room whose controller is stopped is not met with a choice, so such a stay
has no arrival row; what they then do still counts. Whatever the controller changes by itself during
a stay ends the choice before it and is not a decision of its own.

### `answers.parquet`

Home Assistant can ask the household things on the phone, and what comes back is the nearest thing
to ground truth the tables have. A question is put by a script that fires a `phone_question_asked`
event when it asks. Everything that becomes of the question then fires a `phone_question_answered`
event, as often as it happens: an answer on the phone or on the questions page, a changed or removed
answer, a swipe, the notification running out. A "why" prompt, asked after a lighting adjustment, is
one of those questions (`lighting_why`, with the room among its details). The archive also holds
"why" prompts that were notifications of their own, tagged `lighting_why_<room>`; those are read
from the notification and from what the phone reported under its tag.

| Column | Meaning |
|---|---|
| `asked_at`, `question`, `experiment`, `message` | when it was asked, which question (`why`, or the script's id for it), what it was for, and its wording |
| `room`, `decision` | the room it asked about, if any, and the moment of the decision it followed |
| `outcome` | where it stands: `answered`, `dismissed` when it was swiped away, `no_answer` when it ran out of time, `not_asked` when the script declined to ask. A removed answer leaves what happened to the notification |
| `answer`, `answered_at` | the newest answer, and when it was given |
| `first_outcome` | what happened first. A question answered hours later on the page is `answered` with a `first_outcome` of `no_answer`, and going unanswered at the time is a signal of its own |

### `watched.parquet`

While the integration only watches, it fires a `scene_automation_decision` event for each arrival:
the lighting the room ended up with, and the look its policy names for that moment. This table sets
each beside the decision the tables hold for the same arrival, which is how the policy is judged
before it is trusted with a light. A room that showed something other than the policy's look and
was then changed by its occupant is a case the policy might have got right; one that was left alone
is a case where the policy would have gone against a choice nobody minded.

| Column | Meaning |
|---|---|
| `moment`, `room`, `slot` | when someone arrived, where, and the time-of-day slot then |
| `look` | what each of the room's lights was doing once the lighting had settled, as JSON |
| `policy_look`, `would_choose` | the place among the room's looks of the one the policy names, and that look as JSON; empty when the policy has no choice for the slot |
| `agrees` | whether the room showed that look; empty when the policy has no choice or a light was out of reach |
| `decision`, `corrected` | the moment of the tables' decision for the same arrival, and whether an occupant corrected it |

Not answering is recorded like any other outcome.

A look lists each light as `off`, `on`, `on@<brightness>` or `on@<brightness>/<colour>`, where the
colour is a colour temperature such as `2700K` or a colour such as `hs41,100`. The recorder stores
only whether a light is on, but it logs every service call with its parameters, so a light's
brightness and colour are taken from the calls that set them.

A look is what was asked for, not necessarily what the bulbs did. A light that reports a state by
itself, as when it comes back after dropping out, or that is switched at its own device, keeps the
value it was last given some other way: those switches are a fallback, and using one says
nothing about the lighting anyone wanted. The exception is a light named in its room's
`own_controls`, whose wall control is how it is meant to be set.

The controller flashing a room's `indicator` light is feedback, not lighting: the light keeps the
value it had, and the flash is counted by what its colour means.

The run also prints, per room, which sensors saw the stays, how many arrivals were corrected, what
occupants did later, and how often the controller changed the lighting by itself.

Rooms are defined in a TOML file kept outside this repository:

```toml
timezone = "Europe/London"
controller_accounts = ["0123456789abcdef0123456789abcdef"]   # user ids the lighting controller acts through
corrections_deliberate_from = "2026-06-01T00:00:00+01:00"    # the household corrects on purpose from here

[context]                               # applies to every room
time_of_day = "sensor.current_tod"

[indications]                           # colour the controller flashes -> what it means
limit = [255, 200, 0]

[nobody_home]                           # how the household says it is leaving, and what shows a return
after = { entity = "sensor.hall_button_action", states = ["hold"] }
until = { entity = "binary_sensor.front_door", state = "on" }
grace_seconds = 300                     # people are still on their way out

[rooms.kitchen]
occupancy = "binary_sensor.kitchen_motion"
indicator = "light.kitchen_nightlight"
clear_delay_seconds = 300
level_scenes = "scene.kitchen_level_{}"
layout_changes = ["2026-01-15T00:00:00+00:00"]   # when the fixtures were rearranged
lights = ["light.kitchen_sink", "light.kitchen_table"]
own_controls = ["light.kitchen_table"]  # its wall dimmer is a real choice, not a fallback
stopped = "binary_sensor.kitchen_lighting_stopped"   # on while the controller leaves the room alone
buttons = ["event.kitchen_switch_up", "event.kitchen_switch_down"]   # presses that ask the controller for something

[rooms.kitchen.sensors]                 # the separate detectors behind the occupancy sensor
motion = "binary_sensor.kitchen_pir"
radar = "binary_sensor.kitchen_radar"

[rooms.kitchen.activity]                # what the occupants are doing; a change is something they did
tv = "media_player.kitchen_tv"

[rooms.kitchen.context]                 # a person changing one of these in the app is an occupant action
offset = "input_number.kitchen_offset"
```

## Replay (`lighting_replay`)

Scores what a predictor would have chosen for each past arrival, replaying the decisions in the order
they happened. Every prediction is made from the room's earlier decisions only, and arrivals in the
first few days are learned from but not scored.

```powershell
.\.venv\Scripts\python.exe -m lighting_replay.replay --decisions tables\decisions.parquet
```

A prediction is right when it names both the level and the look that turned out to be wanted. What
is learned from is every decision at which the controller or an occupant set the lighting, or which
an occupant then corrected; dimming on the way out and detections with nobody home are left out.
Three tables are printed:

- every scored arrival, which mostly shows agreement with the controller, because most arrivals are
  left as it lit them;
- the arrivals an occupant corrected, which is where a predictor is really tested;
- the arrivals left alone for five minutes or more, long enough for someone to have objected.

Each table has a row per predictor and a column per room:

- `controller`: what the current controller applied, which includes the offset its users maintain
  by hand.
- `clock only`: the most common outcome for the time-of-day slot.
- `previous decision`: whatever was last wanted in the room.
- `model`: earlier decisions vote, weighted by how much of their context matches, with no preference
  for recent ones.
- `model without <group>`: the same with one group of inputs left out, which shows what that group
  adds. New inputs are added to a group in `predictors.py` and judged the same way.

## Looks and policy (`lighting_replay.policy`)

Derives, for each room, the looks its occupants turned out to want and a first lighting policy.

```powershell
.\.venv\Scripts\python.exe -m lighting_replay.policy --decisions tables\decisions.parquet --rooms rooms.toml --out policy.json
```

A room's looks are ordered from darkest to brightest, so "brighter" and "dimmer" each have a next
step and the ladder has as many rungs as the household really uses. A look is kept when it was
wanted at least three times or stood for an hour; anything rarer was a passing arrangement. Having
everything off is always kept. Only decisions in the room's present layout count, and a light that
was out of reach for the whole history is left out of the looks.

The policy names, for each time-of-day slot, the look most often wanted on arrival. It is the same
rule the replay scores as `clock only`, written down in the form a controller can load:

```json
{"rooms": {"kitchen": {"layout": 0, "looks": [{"lights": {"light.kitchen_sink": "off"}, "brightness": 0.0, "wanted": 4, "stood_hours": 1.5}],
                       "arrival": {"evening": 0}}}}
```

## Daily run (`lighting_replay.daily`)

Runs the three steps above in order and keeps what they print as a report named after the last day
the archive holds, so each morning the tables hold yesterday and there is a dated record of what
they showed:

```powershell
.\.venv\Scripts\python.exe -m lighting_replay.daily --archive F:\ha-history --rooms rooms.toml --out tables
```

It leaves `visits.parquet`, `decisions.parquet`, `answers.parquet`, `watched.parquet`, `policy.json`
and `reports\<date>.txt` in the output directory. Schedule it shortly after the archive.

### Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```
