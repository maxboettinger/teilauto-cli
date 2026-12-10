# Noridoc: teilauto (package)

Path: @/src/teilauto

### Overview

The `teilauto` Python package — a publish-ready CLI (PyPI `teilauto-cli`, command `teilauto`) for the teilauto/CityFlitzer carsharing service, built on the reverse-engineered Cantamen `casirest/v3` API. The package is strictly layered; each subpackage has its own docs.md.

### How it fits into the larger codebase

This is the entire application; @/tests exercises it via click's `CliRunner` and respx-mocked HTTP. `__init__.py` only exposes `__version__` (from installed package metadata, `0.0.0.dev0` on an uninstalled checkout).

### Core Implementation

Layering, top to bottom — imports only ever point downward, and two invariants are enforced by convention throughout: **the CLI never touches httpx** and **services never print**.

| Layer | Responsibility |
| --- | --- |
| @/src/teilauto/cli | rich-click commands, all terminal output, exit-code mapping, autobook safety rails |
| @/src/teilauto/output | rich renderers, untrusted-text sanitizing, strict `--json` serialization |
| @/src/teilauto/services | availability merge, deadline-aware watch loop, notifiers |
| @/src/teilauto/api | `CantamenClient` (httpx, GET-only retries, error mapping, response shape checks), frozen models, `TeilautoError` hierarchy |
| @/src/teilauto/core | validated config (defaults ← file ← env), secret/token store, DST-aware time parsing, haversine |

Data path for the flagship flow: `cli/autobook.py` (lock, existing-booking check via `GET /bookings`) → `services/watcher.watch()` polling `services/availability.find_cars()` until the cutoff → `api/client.CantamenClient` (`/pointsofinterest` + `/bookingproposals`, then one unretried `POST /bookings`, reconciled via `GET /bookings` when its outcome is unclear) → notification fan-out via `services/notify` → exit code from `api/errors.py` via `cli.main()`. `autobook` deliberately never calls `/prices`; see @/src/teilauto/cli/docs.md and @/src/teilauto/api/docs.md for why.

### Things to Know

- Every module starts with `from __future__ import annotations`; the package supports Python 3.10+ (hence `tomli` fallback in core and `timezone.utc` instead of `datetime.UTC`).
- All timestamps cross the API boundary as UTC `...T...Z` strings at whole-second precision (`iso_utc` in @/src/teilauto/api/client.py). Models keep them as raw strings; `parse_api_time` in @/src/teilauto/api/models.py parses them for window comparisons, and only @/src/teilauto/output/render.py localizes them for humans.
- Exit codes are a stable contract: 0 ok, 1 generic/API/config error (including an ambiguous booking), 2 usage, invalid window or autobook no-match, 3 auth required or token expired, 4 not found.
- Text from the API or notifiers is untrusted: it passes through `sanitize_text` (@/src/teilauto/output/render.py) and Rich `escape` before it reaches the terminal.
- The design spec lives at @/docs/superpowers/specs/2026-07-12-teilauto-cli-design.md and the task-by-task implementation plan at @/docs/superpowers/plans/2026-07-12-teilauto-cli.md; `docs/` is gitignored/local-only (see @/docs.md), so these paths only resolve on a checkout that still has the local working artifacts.

Created and maintained by Nori.
