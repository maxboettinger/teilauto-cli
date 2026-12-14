# teilauto-cli reference

[Quick start](README.md) · [Notifications](#notifications) · [Configuration](#configuration) · [Scripting](#scripting)

This guide covers teilauto-cli 0.2.0. See the [changelog](CHANGELOG.md) for changes since 0.1.0.

## Find a car

```sh
teilauto cars list --available --from "tomorrow 09:00" --for 1h30m
teilauto cars list --lat 51.3409 --lng 12.3748 --radius 800 --type all
teilauto cars show CAR_ID
teilauto price CAR_ID --for 1h
```

Use the ID from the first column of `cars list`. By default, the list includes
busy CityFlitzers. Add `--available` to require the entire time window, or
`--type all` to include station cars. Cars with unknown distances appear last.
`cars show` lists blocked periods for the next 24 hours.

Sign in if `price` returns `unknown`. For CityFlitzers the API quotes a
48-hour cap even for a shorter trip. The bill depends on time and distance.
The first hour costs a full hour, then billing continues in 15-minute increments.

### Times

Use `--from` with either a duration such as `--for 90m` or an end time such as
`--until 10:30`. A bare end time falls on the start date or, if it would be
at or before the start, the next day.

Times use the system time zone. You can specify `now`, `"today 18:00"`,
`"tomorrow 09:00"` or an ISO 8601 timestamp. If the clocks change and a local
time occurs twice, include the offset, as in `2027-10-31T02:30+01:00`.
The CLI rejects local times that do not exist.

## Accounts and operators

The default operator is teilauto Mitteldeutschland, ID `118`. Keep this
setting for CityFlitzers. For another operator, find its ID before signing in.
This example selects teilAuto Neckar-Alb.

```sh
teilauto providers list
teilauto config set api.prov_id 19
teilauto auth login
teilauto auth status
```

Enter your email or customer number and password at the prompts. The CLI
saves only the session token, usually valid for about 90 days. Run
`teilauto auth logout` to remove it. Sign in again after changing
`api.prov_id` or `api.key`.

## Bookings and bills

These commands require a login. Replace each ID with one from the corresponding list.

| Command | Result |
| --- | --- |
| `teilauto bookings create CAR_ID --for 1h` | Shows the car, time and estimate before asking you to confirm a paid booking. |
| `teilauto bookings list` | Lists current and upcoming bookings. Add `--all` for past trips. |
| `teilauto bookings show BOOKING_ID` | Shows the car, times and booking status. |
| `teilauto bookings cancel BOOKING_ID` | Asks you to confirm cancellation. |
| `teilauto bills list --year 2026` | Lists bills and totals by currency. Omit `--year` for all years. |
| `teilauto bills download BILL_ID` | Saves the itemized PDF in the current directory. Use `--out FILE` to choose a path. |

## Automatic booking

```sh
teilauto autobook --radius 800 --min-fuel 25 --for 1h --deadline "today 18:00" --dry-run
```

This looks for a CityFlitzer with at least 25% fuel, available for the next
hour. `--deadline` limits the search. Use `--until` instead of `--for` to fix
the end of the booking. The earlier cutoff wins. A bare deadline such as
`18:00` can mean tomorrow if that time has passed.

A dry run stops at the first match. You can run it without an account, but
an expired stored token stops the search with exit code 3. A dry run skips
the lock and the check for existing bookings. It still sends any configured
notifications.

**Removing `--dry-run` allows a paid booking.** You confirm the criteria once.
The CLI checks for current or upcoming bookings unless you pass
`--allow-existing`. Only one live run can use the same configuration directory
at a time.

The CLI tries the nearest available car with known coordinates first. It
skips a car after three failed attempts and respects server rate limits.
If a request times out, the CLI checks for an overlapping booking for the
same car. If it cannot verify the result, it stops with status `unknown`.
Check `teilauto bookings list` or the app before trying again.

## Notifications

Both `watch` and `autobook` use the channels in `notify.channels`.
Without a channel, results appear only in the terminal.

### Telegram

Create a bot with [BotFather](https://t.me/BotFather), start a chat with it
and replace `CHAT_ID` with your chat ID. Enter the token at the hidden prompt
to keep it out of shell history.

```sh
teilauto config set notify.telegram.bot_token
teilauto config set notify.telegram.chat_id CHAT_ID
teilauto config set notify.channels telegram
teilauto notify test
```

### ntfy

Subscribe to a long, random topic in the [ntfy app](https://ntfy.sh/).
Anyone who knows a public topic can read alerts, including car locations.
Replace `YOUR_TOPIC` with the same name.

```sh
teilauto config set notify.ntfy.topic YOUR_TOPIC
teilauto config set notify.channels ntfy
teilauto notify test
```

Use `teilauto config set notify.channels telegram,ntfy` for both channels.
Run `teilauto config set notify.channels ""` to disable both.

## Configuration

```sh
teilauto config path
teilauto config list
teilauto config set location.radius_m 800
teilauto config get location.radius_m
teilauto config unset location.radius_m
```

`config path` prints the location of the TOML file. `config list` shows
effective settings. Environment variables override the file, which overrides
the defaults. For example, `TEILAUTO_LOCATION_RADIUS_M=800` sets
`location.radius_m` to 800 metres.

| Key | Default |
| --- | --- |
| `location.lat`, `location.lng` | `51.3455`, `12.3821` near Leipzig Hauptbahnhof |
| `location.radius_m` | 500 metres |
| `defaults.min_fuel` | 0%. The CLI counts unknown fuel as zero. |
| `defaults.window_min` | 30 minutes for searches, manual bookings, prices and `watch`. `autobook` defaults to one hour. |
| `defaults.interval_sec` | 120 seconds for `watch` and `autobook`, minimum 15 |
| `api.prov_id` | `118` |
| `api.key` | Empty. The CLI selects the teilauto website key for `118` and the Carsharing Deutschland key for other operators. |
| `notify.channels` | None |
| `notify.telegram.chat_id`, `notify.ntfy.topic` | Empty |
| `notify.ntfy.server` | `https://ntfy.sh` |

The CLI stores session and Telegram bot tokens in the OS keyring. If the
keyring is unavailable, it writes them to `secrets.json` in the configuration
directory with permissions `0600`. `TEILAUTO_TOKEN` and `TEILAUTO_TG_BOT_TOKEN`
override stored tokens. `TEILAUTO_CONFIG_DIR` changes the directory but leaves
the keyring shared across configurations.

## Scripting

Commands with `--json` write a single JSON document to standard output.
Check the exit code before reading the result. Some errors produce only
a diagnostic on standard error.

```sh
teilauto cars list --available --json | jq -r '.[].car.name'
teilauto auth status --json | jq '.expiry'
```

For `bookings create`, `bookings cancel` and `autobook`, JSON mode requires
`--yes`. This skips confirmation, including for paid bookings.

| Exit code | Meaning |
| --- | --- |
| 0 | Success, including an empty search or a dry run that found a car. |
| 1 | Command failed, confirmation declined or booking outcome unknown. |
| 2 | Invalid arguments or no match before the automatic booking cutoff. |
| 3 | Login required, invalid or expired. |
| 4 | Requested item unavailable by ID. |
| 130 | Interrupted with Ctrl+C. |

For `autobook`, inspect `status` when present. A match returns `booked` or
`dry_run`. A search with at least one successful check can end with
`no_match`. If every check failed, the CLI returns `error` and exits with
code 1. Treat `unknown` as a possible booking.

## Responsible use

Use your own account and keep the two-minute polling interval unless you
need to change it. The CLI uses the booking site's undocumented Cantamen
API. Neither teilauto nor Cantamen maintains or endorses this client.

## Development

From a checkout, run the tests and style checks with [uv](https://docs.astral.sh/uv/).

```sh
uv sync --dev
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```
