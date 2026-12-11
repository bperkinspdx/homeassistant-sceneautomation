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

## Visits (`lighting_data`)

Rebuilds, from the archive, every stay in a room and the lighting it met, kept and left. This is the
table a lighting model is trained and scored on.

```powershell
.\.venv\Scripts\python.exe -m lighting_data.build --archive F:\ha-history --rooms rooms.toml --out visits.parquet
```

A stay starts when a room's occupancy sensor turns on and ends when it turns off; absences shorter
than the room's clear delay belong to the same stay. Each row holds:

| Column | Meaning |
|---|---|
| `room`, `layout` | the room, and which arrangement of its fixtures was in place |
| `start`, `end`, `duration_s`, `local_hour`, `weekday` | when, in UTC and in the house's time zone |
| `stopped` | whether the controller was leaving the room alone when the stay began, so nobody was met with a choice |
| `nobody_home` | whether the stay began while the house was empty, so whatever the sensors saw was not a person |
| `seen_by` | which of the room's named sensors detected something during the stay |
| `entry_level`, `settled_level` | the level the current controller applied on arrival, and the level in effect for most of the stay |
| `entry_look`, `settled_look`, `exit_look` | the lighting asked for shortly after arrival, for most of the stay, and at the end |
| `look_changes`, `corrected` | how often the lighting changed, and whether what the stay mostly had differs from what it met |
| `changes_by_*` | how many light changes during the stay were made by the controller, by a person through Home Assistant, by another automation, at a wall control, and at a device's own switch |
| `indications_*` | how many times the controller flashed the room's indicator light during the stay, by meaning |
| `context_*` | the state on arrival of each context entity the room definition names |
| `sun_elevation`, `sun_azimuth` | where the sun was on arrival, when the room definitions give the house's `latitude` and `longitude` |

A look lists each light as `off`, `on` or `on@<brightness>`. The recorder stores only whether a light
is on, but it logs every service call with its parameters, so a light's brightness is taken from the
call that set it.

A look is what was asked for, not necessarily what the bulbs did. A light that reports a state by
itself, as when it comes back after dropping out, or that is switched at its own device, keeps the
value it was last given some other way: those switches are a fallback, and using one says
nothing about the lighting anyone wanted. The exception is a light named in its room's
`own_controls`, whose wall control is how it is meant to be set.

The controller flashing a room's `indicator` light is feedback, not lighting: the light keeps the
value it had, and the flash is counted by what its colour means.

The run also prints, per room, how often the controller's choice stood, next to the best that any
rule knowing only the room and the time of day could have done, and which sensors saw the stays that
happened with nobody home next to those that saw the rest.

Rooms are defined in a TOML file kept outside this repository:

```toml
timezone = "Europe/London"
controller_accounts = ["0123456789abcdef0123456789abcdef"]   # user ids the lighting controller acts through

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

[rooms.kitchen.sensors]                 # the separate detectors behind the occupancy sensor
motion = "binary_sensor.kitchen_pir"
radar = "binary_sensor.kitchen_radar"

[rooms.kitchen.context]
offset = "input_number.kitchen_offset"
```

## Replay (`lighting_replay`)

Scores what a predictor would have chosen for each past arrival, replaying the visits in the order
they happened. Every prediction is made from the room's earlier visits only, and visits in the first
few days are learned from but not scored. Stays that began with nobody home or with the controller
stopped are neither scored nor learned from.

```powershell
.\.venv\Scripts\python.exe -m lighting_replay.replay --visits visits.parquet
```

A prediction is right when it names both the level and the look the visit settled on. Two tables
are printed: one over every scored arrival, and one over only the arrivals whose lighting was changed
during the stay. Most arrivals are left as the controller lit them, so the first table mostly shows
agreement with the controller; the second is where a predictor is really tested. Each table has a row
per predictor and a column per room:

- `controller`: what the current controller applied, which includes the offset its users maintain
  by hand.
- `clock only`: the most common outcome for the time-of-day slot.
- `previous visit`: whatever the room settled on last time.
- `model`: earlier visits vote, weighted by how much of their context matches, with no preference
  for recent ones.
- `model without <group>`: the same with one group of inputs left out, which shows what that group
  adds. New inputs are added to a group in `predictors.py` and judged the same way.

### Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```
