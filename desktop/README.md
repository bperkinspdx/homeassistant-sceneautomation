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
| `entry_level`, `settled_level` | the level the current controller applied on arrival, and the level in effect for most of the stay |
| `entry_look`, `settled_look`, `exit_look` | which lights were on shortly after arrival, for most of the stay, and at the end |
| `look_changes`, `corrected` | how often the lighting changed, and whether what the stay mostly had differs from what it met |
| `context_*` | the state on arrival of each context entity the room definition names |

The recorder stores only whether a light is on, not its brightness or colour, so a look is an on/off
pattern and a brightness change is visible only as a change of level.

The run also prints, per room, how often the controller's choice stood, next to the best that any
rule knowing only the room and the time of day could have done.

Rooms are defined in a TOML file kept outside this repository:

```toml
timezone = "Europe/London"

[context]                               # applies to every room
time_of_day = "sensor.current_tod"

[rooms.kitchen]
occupancy = "binary_sensor.kitchen_motion"
clear_delay_seconds = 300
level_scenes = "scene.kitchen_level_{}"
layout_changes = ["2026-01-15T00:00:00+00:00"]   # when the fixtures were rearranged
lights = ["light.kitchen_sink", "light.kitchen_table"]

[rooms.kitchen.context]
offset = "input_number.kitchen_offset"
```

### Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```
