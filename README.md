<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/teilauto-cli-dark.svg">
    <source srcset="assets/teilauto-cli.svg" type="image/svg+xml">
    <img src="https://raw.githubusercontent.com/maxboettinger/teilauto-cli/main/assets/teilauto-cli.png" width="96" height="96" alt="Car in a parking bay with a green availability bar">
  </picture>
</p>

<h1 align="center">teilauto-cli</h1>

<p align="center">
  Find a CityFlitzer, watch for availability or book the nearest car.<br>
  An unofficial CLI for <a href="https://teilauto.net/">teilauto</a> car sharing.
</p>

## Find a car

You need [uv](https://docs.astral.sh/uv/) and Python 3.10 or later.
You can search without signing in.

```sh
uv tool install 'teilauto-cli>=0.2.0'
teilauto cars list --available --for 1h
```

The search starts at Leipzig Hauptbahnhof. It lists cars within 500 metres
that are free for the next hour, closest first.

To change the search location, save your coordinates once. This example
searches within 800 metres of Leipzig Markt.

```sh
teilauto config set location.lat 51.3409
teilauto config set location.lng 12.3748
teilauto cars list --available --radius 800 --for 1h
```

## Get an alert

```sh
teilauto watch --radius 800
```

`watch` lists available cars, then checks every two minutes for new matches.
It never books. Press Ctrl+C to stop.

For phone alerts, [set up Telegram or ntfy](https://github.com/maxboettinger/teilauto-cli/blob/main/REFERENCE.md#notifications).

## Book a car

Try a dry run first. It shows the closest match and stops. Check the date
in the prompt. A bare deadline such as `18:00` can mean tomorrow.

```sh
teilauto autobook --radius 800 --deadline 18:00 --dry-run
```

**Confirming the search below authorizes a paid booking.** The CLI books
the closest match without asking again. Use version 0.2.0 or later.
Version 0.1.0 can repeat a booking request after a timeout.

```sh
teilauto auth login
teilauto autobook --radius 800 --deadline 18:00
```

To choose a specific car, replace `CAR_ID` with an ID from `cars list`.

```sh
teilauto bookings create CAR_ID --for 1h
teilauto bookings list
```

## Reference

Run `teilauto --help` for commands or `teilauto cars list --help` for search options.

[Command reference](https://github.com/maxboettinger/teilauto-cli/blob/main/REFERENCE.md) ·
[Changelog](https://github.com/maxboettinger/teilauto-cli/blob/main/CHANGELOG.md) ·
[MIT license](https://github.com/maxboettinger/teilauto-cli/blob/main/LICENSE)
