from __future__ import annotations

import os

import rich_click as click
from rich.markup import escape

from teilauto.api.client import CantamenClient
from teilauto.api.errors import AuthRequiredError
from teilauto.cli.options import json_option
from teilauto.core import tokenstore
from teilauto.core.tokenstore import StoredToken
from teilauto.output.json_out import print_json
from teilauto.output.render import console, kv_panel, local_time


@click.group()
def auth() -> None:
    """Log in to your teilauto account and manage the session token."""


@auth.command()
@click.option(
    "--email",
    "login_name",
    prompt="Email or customer number",
    help="Your account email or customer number (Kundennummer).",
)
@click.option(
    "--password",
    prompt="Password",
    hide_input=True,
    help=(
        "Account password; omit to use the hidden prompt (passing it on the command line "
        "lands in shell history; never stored — only the session token is kept)."
    ),
)
@click.pass_obj
def login(app, login_name: str, password: str) -> None:
    """Authenticate once; the returned token is valid for about 90 days."""
    with CantamenClient(api_key=app.settings.request_api_key, verbose=app.verbose) as client:
        try:
            info = client.login(login_name, password, prov_id=app.settings.prov_id)
        except AuthRequiredError as exc:
            err = AuthRequiredError("Invalid login or password.")
            err.hint = "Check your email or customer number and your password, and api.prov_id."
            raise err from exc
    tokenstore.save_token(StoredToken(id=info.id, expiry=info.expiry, customer_id=info.customer_id))
    console.print(
        f"[green]✓ Logged in.[/green] Token valid until {escape(local_time(info.expiry))}."
    )


@auth.command()
@json_option
@click.pass_obj
def status(app, as_json: bool) -> None:
    """Show whether you are logged in and until when the token is valid."""
    token = app.token
    expired = token is not None and token.is_expired()
    logged_in = token is not None and not expired
    if as_json:
        print_json(
            {
                "logged_in": logged_in,
                "expired": expired,
                "expiry": token.expiry if token else None,
                "customer_id": token.customer_id if token else None,
            }
        )
        if not logged_in:
            raise SystemExit(3)
        return
    if token is None:
        console.print("[yellow]Not logged in.[/yellow] Run `teilauto auth login`.")
        raise SystemExit(3)
    if expired:
        console.print(
            f"[yellow]Token expired ({local_time(token.expiry)}).[/yellow] "
            "Run `teilauto auth login`."
        )
        raise SystemExit(3)
    console.print(
        kv_panel(
            "Session",
            {
                "logged in": "yes",
                "token expiry": local_time(token.expiry),
                "customer id": token.customer_id or "—",
            },
        )
    )


@auth.command()
def logout() -> None:
    """Delete the stored session token."""
    tokenstore.delete_token()
    console.print("Logged out — token removed.")
    if os.getenv("TEILAUTO_TOKEN"):
        console.print(
            "[yellow]Note:[/yellow] TEILAUTO_TOKEN is set in your environment "
            "and still provides a session token."
        )
