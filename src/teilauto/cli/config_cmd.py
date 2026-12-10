from __future__ import annotations

import os

import rich_click as click
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from teilauto.api.errors import ConfigError
from teilauto.cli.options import json_option
from teilauto.core import config as cfg
from teilauto.core import tokenstore
from teilauto.output.json_out import print_json
from teilauto.output.render import console, sanitize_text

SECRET_KEYS = {"notify.telegram.bot_token": tokenstore.TG_BOT_TOKEN_KEY}
SECRET_ENV_VARS = {"notify.telegram.bot_token": "TEILAUTO_TG_BOT_TOKEN"}


def _check_key(key: str) -> None:
    if key not in cfg.KNOWN_KEYS and key not in SECRET_KEYS:
        valid = ", ".join((*cfg.KNOWN_KEYS, *SECRET_KEYS))
        raise ConfigError(f"Unknown config key: {key!r}.", hint=f"Valid keys: {valid}")


@click.group("config")
def config_group() -> None:
    """View and edit configuration (config file, overridable via TEILAUTO_* env vars)."""


@config_group.command("list")
@json_option
def list_config(as_json: bool) -> None:
    """Show the effective configuration (defaults + file + environment)."""
    flat = cfg.effective_config()
    if as_json:
        print_json(flat)
        return

    table = Table(title="Configuration", header_style="bold")
    table.add_column("Key")
    table.add_column("Value")
    for key, value in flat.items():
        table.add_row(Text(key), Text(sanitize_text(repr(value))))
    console.print(table)


@config_group.command("get")
@click.argument("key")
def get_config(key: str) -> None:
    """Print one effective config value (secrets show only whether they are set)."""
    _check_key(key)
    if key in SECRET_KEYS:
        env_name = SECRET_ENV_VARS.get(key)
        value = (os.getenv(env_name) if env_name else None) or tokenstore.load_secret(
            SECRET_KEYS[key]
        )
        click.echo("(set)" if value else "(not set)")
        return
    click.echo(cfg.effective_config()[key])


@config_group.command("set")
@click.argument("key")
@click.argument("value", required=False, default=None)
def set_config(key: str, value: str | None) -> None:
    """Set a config value, e.g. `teilauto config set location.radius_m 800`.

    Secrets (notify.telegram.bot_token) are stored in the OS keyring, not the file.
    Omit VALUE for secret keys to enter it via a hidden prompt, or set
    TEILAUTO_TG_BOT_TOKEN in the environment (passing a secret as VALUE lands in
    shell history).
    """
    _check_key(key)
    if key in SECRET_KEYS:
        if value is None:
            value = click.prompt(f"Value for {key}", hide_input=True)
        tokenstore.save_secret(SECRET_KEYS[key], value)
        console.print(f"[green]✓[/green] {escape(key)} stored securely.")
        return
    if value is None:
        raise click.UsageError(f"Missing argument 'VALUE' for {key}.")
    parsed = cfg.validate_value(key, cfg.parse_value_for_key(key, value))
    data = cfg.read_raw()
    cfg.set_value(data, key, parsed)
    cfg.write_raw(data)
    console.print(f"[green]✓[/green] {escape(key)} = {escape(sanitize_text(repr(parsed)))}")


@config_group.command("unset")
@click.argument("key")
def unset_config(key: str) -> None:
    """Remove a value from the config file (reverts to the default)."""
    _check_key(key)
    if key in SECRET_KEYS:
        tokenstore.delete_secret(SECRET_KEYS[key])
        console.print(f"[green]✓[/green] {escape(key)} removed.")
        return
    data = cfg.read_raw()
    cfg.unset_value(data, key)
    cfg.write_raw(data)
    console.print(f"[green]✓[/green] {escape(key)} removed.")


@config_group.command("path")
def config_path() -> None:
    """Print the config file location."""
    click.echo(cfg.config_file())
