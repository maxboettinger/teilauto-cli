from __future__ import annotations

import json
import stat
import sys

import pytest
from keyring.errors import NoKeyringError

from teilauto.core import tokenstore
from teilauto.core.tokenstore import StoredToken


class _WorkingKeyring:
    def __init__(self):
        self.store = {}

    def set_password(self, service, name, value):
        self.store[(service, name)] = value

    def get_password(self, service, name):
        return self.store.get((service, name))

    def delete_password(self, service, name):
        self.store.pop((service, name), None)


class _BrokenKeyring:
    def set_password(self, *a):
        raise NoKeyringError("no backend")

    def get_password(self, *a):
        raise NoKeyringError("no backend")

    def delete_password(self, *a):
        raise NoKeyringError("no backend")


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("TEILAUTO_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("TEILAUTO_TOKEN", raising=False)
    return tmp_path


def test_secret_roundtrip_via_keyring(config_home, monkeypatch):
    monkeypatch.setattr(tokenstore, "keyring", _WorkingKeyring())
    tokenstore.save_secret("x", "s3cret")
    assert tokenstore.load_secret("x") == "s3cret"
    tokenstore.delete_secret("x")
    assert tokenstore.load_secret("x") is None


def test_file_fallback_when_keyring_broken(config_home, monkeypatch):
    monkeypatch.setattr(tokenstore, "keyring", _BrokenKeyring())
    tokenstore.save_secret("x", "s3cret")
    secrets_file = config_home / "secrets.json"
    assert secrets_file.is_file()
    assert json.loads(secrets_file.read_text())["x"] == "s3cret"
    if sys.platform != "win32":
        assert stat.S_IMODE(secrets_file.stat().st_mode) == 0o600
    assert tokenstore.load_secret("x") == "s3cret"
    tokenstore.delete_secret("x")
    assert tokenstore.load_secret("x") is None


def test_token_roundtrip(config_home, monkeypatch):
    monkeypatch.setattr(tokenstore, "keyring", _BrokenKeyring())
    token = StoredToken(id="tok-1", expiry="2026-10-10T00:00:00.000Z", customer_id="c1")
    tokenstore.save_token(token)
    assert tokenstore.load_token() == token
    tokenstore.delete_token()
    assert tokenstore.load_token() is None


def test_env_token_wins(config_home, monkeypatch):
    monkeypatch.setattr(tokenstore, "keyring", _BrokenKeyring())
    tokenstore.save_token(StoredToken(id="stored", expiry=None, customer_id=None))
    monkeypatch.setenv("TEILAUTO_TOKEN", "from-env")
    assert tokenstore.load_token() == StoredToken(id="from-env", expiry=None, customer_id=None)


def test_load_warns_once_when_fallback_file_exists(config_home, monkeypatch, capsys):
    monkeypatch.setattr(tokenstore, "keyring", _BrokenKeyring())
    tokenstore.save_secret("x", "s3cret")
    tokenstore._warned_fallback = False  # reset the one-time flag set by save
    assert tokenstore.load_secret("x") == "s3cret"
    tokenstore.load_secret("x")
    err = capsys.readouterr().err
    assert err.count("no usable OS keyring") == 1


def test_stored_token_is_expired():
    from datetime import datetime, timezone

    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    past = StoredToken(id="t", expiry="2026-10-10T00:00:00.000Z", customer_id="c")
    future = StoredToken(id="t", expiry="2099-10-10T00:00:00.000Z", customer_id="c")
    unknown = StoredToken(id="t", expiry=None, customer_id="c")
    bad = StoredToken(id="t", expiry="not-a-date", customer_id="c")
    naive_past = StoredToken(id="t", expiry="2026-10-10T00:00:00", customer_id="c")

    assert past.is_expired(now=now) is True
    assert future.is_expired(now=now) is False
    assert unknown.is_expired(now=now) is False
    assert bad.is_expired(now=now) is False
    assert naive_past.is_expired(now=now) is True


def test_delete_secret_ignores_password_delete_error(config_home, monkeypatch):
    from keyring.errors import PasswordDeleteError

    class _MissingEntryKeyring(_WorkingKeyring):
        def delete_password(self, service, name):
            raise PasswordDeleteError("no such entry")

    monkeypatch.setattr(tokenstore, "keyring", _MissingEntryKeyring())
    tokenstore.delete_secret("x")  # should not raise


def test_delete_secret_raises_config_error_on_real_keyring_failure(config_home, monkeypatch):
    from teilauto.api.errors import ConfigError

    class _LockedKeyring(_WorkingKeyring):
        def delete_password(self, service, name):
            raise RuntimeError("keyring locked")

    monkeypatch.setattr(tokenstore, "keyring", _LockedKeyring())
    with pytest.raises(ConfigError, match="keyring locked"):
        tokenstore.delete_secret("x")


def test_corrupt_secrets_json_raises_config_error_and_logout_recovers(config_home, monkeypatch):
    from keyring.errors import NoKeyringError

    from teilauto.api.errors import ConfigError

    class _NoBackend:
        def set_password(self, *a):
            raise NoKeyringError("no backend")

        def get_password(self, *a):
            raise NoKeyringError("no backend")

        def delete_password(self, *a):
            raise NoKeyringError("no backend")

    monkeypatch.setattr(tokenstore, "keyring", _NoBackend())
    secrets_file = config_home / "secrets.json"
    secrets_file.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(ConfigError, match=r"secrets\.json") as exc_info:
        tokenstore.load_token()
    assert exc_info.value.hint

    # logout / delete_token must recover by resetting the corrupt file
    tokenstore.delete_token()
    assert tokenstore.load_token() is None


def test_corrupt_token_blob_missing_id_raises_config_error_and_logout_keeps_other_secrets(
    config_home, monkeypatch
):
    from keyring.errors import NoKeyringError

    from teilauto.api.errors import ConfigError

    class _NoBackend:
        def set_password(self, *a):
            raise NoKeyringError("no backend")

        def get_password(self, *a):
            raise NoKeyringError("no backend")

        def delete_password(self, *a):
            raise NoKeyringError("no backend")

    monkeypatch.setattr(tokenstore, "keyring", _NoBackend())
    secrets_file = config_home / "secrets.json"
    secrets_file.write_text(
        json.dumps({tokenstore.TOKEN_KEY: "{}", tokenstore.TG_BOT_TOKEN_KEY: "tg-keep"}),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="corrupt") as exc_info:
        tokenstore.load_token()
    assert exc_info.value.hint

    tokenstore.delete_token()
    assert tokenstore.load_token() is None
    assert tokenstore.load_secret(tokenstore.TG_BOT_TOKEN_KEY) == "tg-keep"


def test_delete_secret_raises_when_password_delete_error_leaves_entry(config_home, monkeypatch):
    from keyring.errors import PasswordDeleteError

    from teilauto.api.errors import ConfigError

    class _CancelledDeleteKeyring(_WorkingKeyring):
        def delete_password(self, service, name):
            raise PasswordDeleteError("Cancelled by user")

    kr = _CancelledDeleteKeyring()
    kr.set_password(tokenstore.SERVICE, "x", "still-here")
    monkeypatch.setattr(tokenstore, "keyring", kr)
    with pytest.raises(ConfigError, match="Cancelled by user") as exc_info:
        tokenstore.delete_secret("x")
    assert exc_info.value.exit_code == 1
    assert kr.get_password(tokenstore.SERVICE, "x") == "still-here"


def test_delete_secret_raises_when_password_delete_error_cannot_confirm_absence(
    config_home, monkeypatch
):
    from keyring.errors import PasswordDeleteError

    from teilauto.api.errors import ConfigError

    class _LockedAfterCancelKeyring:
        def delete_password(self, service, name):
            raise PasswordDeleteError("Access denied")

        def get_password(self, service, name):
            raise RuntimeError("Keyring locked")

    monkeypatch.setattr(tokenstore, "keyring", _LockedAfterCancelKeyring())
    with pytest.raises(ConfigError):
        tokenstore.delete_secret("x")


@pytest.mark.parametrize(
    "payload",
    [
        {"id": "tok-1", "expiry": 42, "customer_id": "c1"},
        {"id": "tok-1", "expiry": ["2099-01-01"], "customer_id": "c1"},
        {"id": "tok-1", "expiry": None, "customer_id": 123},
    ],
)
def test_load_token_validates_field_types(config_home, monkeypatch, payload):
    from teilauto.api.errors import ConfigError

    monkeypatch.setattr(tokenstore, "keyring", _BrokenKeyring())
    (config_home / "secrets.json").write_text(
        json.dumps({tokenstore.TOKEN_KEY: json.dumps(payload)}),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="corrupt"):
        tokenstore.load_token()
