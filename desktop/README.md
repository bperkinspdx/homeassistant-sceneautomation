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

### Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```
