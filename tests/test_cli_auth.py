from __future__ import annotations

import json

import httpx

from conftest import plain_words
from teilauto.cli import cli
from teilauto.core import tokenstore


def test_login_stores_token(runner, isolated_config, respx_mock, token_json):
    respx_mock.post("https://de1.cantamen.de/casirest/v3/tokens").mock(
        return_value=httpx.Response(200, json=token_json)
    )
    result = runner.invoke(cli, ["auth", "login"], input="me@example.org\nhunter2\n")
    assert result.exit_code == 0, result.output
    assert "Logged in" in result.output
    stored = tokenstore.load_token()
    assert stored is not None and stored.id == "tok-abc123"


def test_status_logged_in_json(runner, logged_in):
    result = runner.invoke(cli, ["auth", "status", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data["logged_in"] is True
    assert data["customer_id"] == "cust-9"


def test_status_not_logged_in_exits_3(runner, isolated_config):
    result = runner.invoke(cli, ["auth", "status"])
    assert result.exit_code == 3
    assert "Not logged in" in result.output


def test_logout_removes_token(runner, logged_in):
    result = runner.invoke(cli, ["auth", "logout"])
    assert result.exit_code == 0
    assert tokenstore.load_token() is None


def test_status_expired_token_exits_3_and_reports_expired(runner, isolated_config):
    from teilauto.core.tokenstore import StoredToken

    tokenstore.save_token(
        StoredToken(id="tok-old", expiry="2020-01-01T00:00:00.000Z", customer_id="cust-9")
    )
    res_human = runner.invoke(cli, ["auth", "status"])
    assert res_human.exit_code == 3
    assert "expired" in res_human.output.lower()

    res_json = runner.invoke(cli, ["auth", "status", "--json"])
    assert res_json.exit_code == 3
    data = json.loads(res_json.output)
    assert data["logged_in"] is False
    assert data["expired"] is True
    assert data["expiry"] == "2020-01-01T00:00:00.000Z"


def test_expired_token_rejected_by_require_auth_and_omitted_from_readonly(
    runner, isolated_config, respx_mock, poi_json, proposals_json
):
    from conftest import covering_proposals
    from teilauto.api.client import BASE_URL
    from teilauto.api.errors import AuthRequiredError
    from teilauto.core.tokenstore import StoredToken

    tokenstore.save_token(
        StoredToken(id="tok-expired", expiry="2020-01-01T00:00:00.000Z", customer_id="cust-9")
    )
    res_auth = runner.invoke(cli, ["bookings", "list"])
    assert isinstance(res_auth.exception, AuthRequiredError)
    assert "expired" in str(res_auth.exception).lower()

    poi_route = respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(
        return_value=httpx.Response(200, json=poi_json)
    )
    respx_mock.get(f"{BASE_URL}/bookingproposals").mock(
        side_effect=lambda req: httpx.Response(200, json=covering_proposals(proposals_json, req))
    )
    res_read = runner.invoke(cli, ["cars", "list"])
    assert res_read.exit_code == 0, res_read.output
    assert "authorization" not in {k.lower() for k in poi_route.calls.last.request.headers}


def test_login_401_gives_clear_credentials_error(runner, isolated_config, respx_mock):
    from teilauto.api.errors import AuthRequiredError

    respx_mock.post("https://de1.cantamen.de/casirest/v3/tokens").mock(
        return_value=httpx.Response(401, json={"message": "Unauthorized"})
    )
    result = runner.invoke(cli, ["auth", "login"], input="me@example.org\nwrong\n")
    assert isinstance(result.exception, AuthRequiredError)
    assert result.exception.exit_code == 3
    assert "invalid email or password" in str(result.exception).lower()


def test_logout_warns_when_env_token_still_set(runner, logged_in, monkeypatch):
    monkeypatch.setenv("TEILAUTO_TOKEN", "env-tok-123")
    result = runner.invoke(cli, ["auth", "logout"])
    assert result.exit_code == 0, result.output
    assert "TEILAUTO_TOKEN" in result.output


def test_logout_fails_when_keyring_delete_fails(runner, isolated_config, monkeypatch):
    from teilauto.api.errors import ConfigError

    class _FailingDeleteKeyring:
        def delete_password(self, *a):
            raise RuntimeError("dbus timeout")

    monkeypatch.setattr(tokenstore, "keyring", _FailingDeleteKeyring())
    result = runner.invoke(cli, ["auth", "logout"])
    assert isinstance(result.exception, ConfigError)
    assert result.exception.exit_code == 1
    assert "dbus timeout" in str(result.exception)


def test_logout_succeeds_with_corrupt_secrets_file(runner, isolated_config):
    (isolated_config / "secrets.json").write_text("{{{bad", encoding="utf-8")
    result = runner.invoke(cli, ["auth", "logout"])
    assert result.exit_code == 0, result.output
    assert tokenstore.load_token() is None


def test_logout_fails_when_password_delete_error_leaves_credential(
    runner, isolated_config, monkeypatch
):
    from keyring.errors import PasswordDeleteError

    from teilauto.api.errors import ConfigError

    class _CancelledKeyring:
        def __init__(self):
            self.stored = '{"id": "tok-stay", "expiry": null, "customer_id": null}'

        def get_password(self, service, name):
            return self.stored if name == tokenstore.TOKEN_KEY else None

        def delete_password(self, service, name):
            raise PasswordDeleteError("Cancelled by user")

    monkeypatch.setattr(tokenstore, "keyring", _CancelledKeyring())
    result = runner.invoke(cli, ["auth", "logout"])
    assert isinstance(result.exception, ConfigError)
    assert result.exception.exit_code == 1
    assert "Cancelled by user" in str(result.exception)


def test_auth_login_help_warns_about_shell_history(runner, isolated_config):
    result = runner.invoke(cli, ["auth", "login", "--help"])
    assert result.exit_code == 0, result.output
    flat = plain_words(result.output)
    assert "shell history" in flat
    assert "prompt" in flat
