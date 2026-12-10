from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import keyring
from keyring.errors import NoKeyringError, PasswordDeleteError

from teilauto.api.errors import ConfigError
from teilauto.core.config import config_dir

SERVICE = "teilauto-cli"
TOKEN_KEY = "cantamen-token"
TG_BOT_TOKEN_KEY = "telegram-bot-token"

_warned_fallback = False


@dataclass(frozen=True)
class StoredToken:
    id: str
    expiry: str | None
    customer_id: str | None

    def is_expired(self, now: datetime | None = None) -> bool:
        """Return True if the token has a parseable expiry in the past."""
        if not self.expiry or not isinstance(self.expiry, str):
            return False
        iso = self.expiry.strip()
        if iso.endswith(("Z", "z")):
            iso = iso[:-1] + "+00:00"
        try:
            exp = datetime.fromisoformat(iso)
        except ValueError:
            return False
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        ref = now if now is not None else datetime.now(timezone.utc)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)
        return exp <= ref


def _secrets_file() -> Path:
    return config_dir() / "secrets.json"


def _warn_fallback() -> None:
    global _warned_fallback
    if not _warned_fallback:
        print(
            f"warning: no usable OS keyring; storing secrets in {_secrets_file()} (chmod 600)",
            file=sys.stderr,
        )
        _warned_fallback = True


def _file_read() -> dict:
    path = _secrets_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(
            f"Secrets file {path} is corrupt: {exc}",
            hint=f"Delete {path} or run `teilauto auth logout` to reset it.",
        ) from exc
    if not isinstance(data, dict):
        raise ConfigError(
            f"Secrets file {path} is corrupt: expected a JSON object.",
            hint=f"Delete {path} or run `teilauto auth logout` to reset it.",
        )
    return data


def _file_write(data: dict) -> None:
    path = _secrets_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data))
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, path)
    path.chmod(0o600)  # os.replace preserves the tmp file's 0o600; keep as belt-and-braces


def _file_delete_key(name: str) -> None:
    path = _secrets_file()
    if not path.is_file():
        return
    try:
        data = _file_read()
    except ConfigError:
        path.unlink(missing_ok=True)
        return
    if name in data:
        del data[name]
        _file_write(data)


def save_secret(name: str, value: str) -> None:
    try:
        keyring.set_password(SERVICE, name, value)
    except Exception:
        _warn_fallback()
        data = _file_read()
        data[name] = value
        _file_write(data)


def load_secret(name: str) -> str | None:
    try:
        value = keyring.get_password(SERVICE, name)
    except Exception:
        value = None
        if _secrets_file().is_file():
            _warn_fallback()
    if value is not None:
        return value
    raw = _file_read().get(name)
    if raw is not None and not isinstance(raw, str):
        path = _secrets_file()
        raise ConfigError(
            f"Secrets file {path} is corrupt: entry {name!r} is not a string.",
            hint=f"Delete {path} or run `teilauto auth logout` to reset it.",
        )
    return raw


def delete_secret(name: str) -> None:
    keyring_err: Exception | None = None
    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError as exc:
        try:
            still_present = keyring.get_password(SERVICE, name)
        except NoKeyringError:
            still_present = None
        except Exception as check_exc:
            keyring_err = check_exc
        else:
            if still_present is not None:
                keyring_err = exc
    except NoKeyringError:
        if _secrets_file().is_file():
            _warn_fallback()
    except Exception as exc:
        keyring_err = exc
    _file_delete_key(name)
    if keyring_err is not None:
        raise ConfigError(
            f"Failed to remove secret {name!r} from OS keyring: {keyring_err}",
            hint="Unlock or fix your OS keyring and retry, or remove the entry manually.",
        ) from keyring_err


def save_token(token: StoredToken) -> None:
    save_secret(
        TOKEN_KEY,
        json.dumps({"id": token.id, "expiry": token.expiry, "customer_id": token.customer_id}),
    )


def load_token() -> StoredToken | None:
    env_token = os.getenv("TEILAUTO_TOKEN")
    if env_token:
        return StoredToken(id=env_token, expiry=None, customer_id=None)
    raw = load_secret(TOKEN_KEY)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ConfigError(
            f"Stored session token is corrupt (secrets file: {_secrets_file()}).",
            hint="Run `teilauto auth logout` and then `teilauto auth login` to re-authenticate.",
        ) from exc
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
        raise ConfigError(
            f"Stored session token is corrupt (secrets file: {_secrets_file()}).",
            hint="Run `teilauto auth logout` and then `teilauto auth login` to re-authenticate.",
        )
    expiry = data.get("expiry")
    customer_id = data.get("customer_id")
    if (expiry is not None and not isinstance(expiry, str)) or (
        customer_id is not None and not isinstance(customer_id, str)
    ):
        raise ConfigError(
            f"Stored session token is corrupt (secrets file: {_secrets_file()}).",
            hint="Run `teilauto auth logout` and then `teilauto auth login` to re-authenticate.",
        )
    return StoredToken(id=data["id"], expiry=expiry, customer_id=customer_id)


def delete_token() -> None:
    delete_secret(TOKEN_KEY)
