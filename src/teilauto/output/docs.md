# Noridoc: output

Path: @/src/teilauto/output

### Overview

All user-facing rendering: `render.py` holds the shared rich `Console` objects, the untrusted-text sanitizer, the time formatters and the table/panel builders for cars, bookings, and key-value detail views; `json_out.py` converts arbitrary dataclass graphs to strict JSON for the `--json` flag.

### How it fits into the larger codebase

Every command in @/src/teilauto/cli prints through the module-level `console` (stdout) and `err_console` (stderr) defined in `render.py`, including the root error handler in @/src/teilauto/cli/__init__.py. `print_json()` is the single stdout emitter in JSON mode. The renderers take the models from @/src/teilauto/api/models.py and `CarAvailability` from @/src/teilauto/services/availability.py as-is; no layer below this one ever prints. CLI modules import `sanitize_text` and `format_local` from here for their own markup strings and confirmation panels.

### Core Implementation

`render.py`:

- `sanitize_text(value, allow_newline=False)` strips C0/C1 control characters and DEL from untrusted text, so API-supplied strings cannot move the cursor or inject terminal escape sequences. Callers that build Rich markup strings also apply `rich.markup.escape`.
- `format_local(dt)` renders `%Y-%m-%d %H:%M ±HH:MM` in local time (a naive `datetime` is treated as UTC). `local_time_with_offset(iso)` parses an API timestamp (`Z` accepted, an offset-less value treated as UTC) and formats it the same way, returning `—` when missing or unparsable. `local_time` is an alias for it.
- `cars_table` / `bookings_table` / `unavailability_table` build rich Tables, and `kv_panel` builds the aligned key-value panels used for car detail, booking and cancel confirmation, auth status, and the autobook criteria. All cell values and panel values are sanitized and wrapped in `Text`, so they are never parsed as markup.
- `fuel_text` color-codes fuel (green ≥50%, yellow ≥25%, red below, dim `?` for unknown). Rich auto-degrades to plain text on non-TTY output.

`json_out.py`: `to_jsonable` recursively unwraps dataclasses (by field), dicts, lists/tuples, `datetime` (to ISO), and `Path` (to str); `print_json` emits exactly one indented, non-ASCII-escaped JSON document via `click.echo` with `allow_nan=False`, so a NaN or infinity raises instead of producing invalid JSON.

### Things to Know

- The stdout-purity invariant for `--json` lives in the callers, but this module enables it: progress/diagnostics go through `err_console`, data through `print_json`, so `teilauto ... --json | jq` always sees a single document.
- JSON schemas mirror the dataclass fields (snake_case); `Booking` and `Price` include their `raw` API dict, so JSON consumers see the full upstream payload.
- Timestamps inside JSON output remain the API's raw ISO strings (models store strings, not datetimes); only human rendering localizes them.
- Human-readable times always carry the date and UTC offset, so a confirmation panel shows which day and which DST offset a window uses.

Created and maintained by Nori.
