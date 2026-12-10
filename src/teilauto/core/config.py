from __future__ import annotations

import copy
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

import platformdirs
import tomli_w

from teilauto.api.client import PROV_ID, default_api_key
from teilauto.api.errors import ConfigError

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

MIN_INTERVAL_SEC = 15  # polling etiquette floor for watch and autobook
VALID_CHANNELS: frozenset[str] = frozenset({"telegram", "ntfy"})

DEFAULTS: dict = {
    "location": {"lat": 51.3455, "lng": 12.3821, "radius_m": 500},
    "defaults": {"min_fuel": 0.0, "window_min": 30, "interval_sec": 120},
    "api": {"prov_id": PROV_ID, "key": ""},
    "notify": {
        "channels": [],
        "telegram": {"chat_id": ""},
        "ntfy": {"topic": "", "server": "https://ntfy.sh"},
    },
}


def _leaf_keys(tree: dict, prefix: str = "") -> list[str]:
    keys: list[str] = []
    for name, value in tree.items():
        dotted = f"{prefix}{name}"
        if isinstance(value, dict):
            keys.extend(_leaf_keys(value, f"{dotted}."))
        else:
            keys.append(dotted)
    return keys


KNOWN_KEYS: tuple[str, ...] = tuple(_leaf_keys(DEFAULTS))


def config_dir() -> Path:
    override = os.getenv("TEILAUTO_CONFIG_DIR")
    if override:
        return Path(override)
    return platformdirs.user_config_path("teilauto")


def config_file() -> Path:
    return config_dir() / "config.toml"


def read_raw(path: Path | None = None) -> dict:
    path = path or config_file()
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(
            f"Config file {path} is not valid TOML: {exc}",
            hint="Fix the file or delete it to start fresh "
            "(`teilauto config path` shows its location).",
        ) from exc


def write_raw(data: dict, path: Path | None = None) -> None:
    path = path or config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        tomli_w.dump(data, fh)


def get_value(data: dict, key: str):
    node = data
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def set_value(data: dict, key: str, value: object) -> None:
    parts = key.split(".")
    node = data
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def unset_value(data: dict, key: str) -> None:
    parts = key.split(".")
    node = data
    for part in parts[:-1]:
        node = node.get(part)
        if not isinstance(node, dict):
            return
    node.pop(parts[-1], None)


def coerce_value(text: str) -> object:
    low = text.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    if "," in text:
        return [part.strip() for part in text.split(",") if part.strip()]
    return text


def _cast(key: str, value: object, caster):
    try:
        return caster(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"Invalid config value for {key}: {value!r} ({exc})",
            hint="Fix it with `teilauto config set <key> <value>` "
            "or `teilauto config unset <key>`.",
        ) from exc


def _split_list(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def parse_value_for_key(key: str, text: str) -> object:
    """Parse raw text according to the DEFAULTS leaf type for `key`."""
    default = get_value(DEFAULTS, key)
    if isinstance(default, bool):
        low = text.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
        raise ConfigError(
            f"Invalid config value for {key}: expected 'true' or 'false', got {text!r}.",
            hint=f"`teilauto config set {key} true|false`",
        )
    if isinstance(default, int):
        try:
            return int(text.strip())
        except ValueError as exc:
            raise ConfigError(
                f"Invalid config value for {key}: expected an integer, got {text!r}.",
                hint=f"`teilauto config set {key} <integer>`",
            ) from exc
    if isinstance(default, float):
        try:
            value = float(text.strip())
        except ValueError as exc:
            raise ConfigError(
                f"Invalid config value for {key}: expected a number, got {text!r}.",
                hint=f"`teilauto config set {key} <number>`",
            ) from exc
        if not math.isfinite(value):
            raise ConfigError(
                f"Invalid config value for {key}: must be a finite number, got {text!r}.",
                hint=f"`teilauto config set {key} <number>`",
            )
        return value
    if isinstance(default, list):
        return _split_list(text)
    return text


def _normalize_channels(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = _split_list(value)
    elif isinstance(value, (list, tuple)):
        items = []
        for item in value:
            if not isinstance(item, str):
                raise ConfigError(
                    f"Invalid config value for notify.channels: expected strings, got {item!r}.",
                    hint="Valid channels: telegram, ntfy.",
                )
            items.append(item.strip())
    else:
        raise ConfigError(
            f"Invalid config value for notify.channels: expected a list, got {value!r}.",
            hint="Valid channels: telegram, ntfy.",
        )
    unknown = [ch for ch in items if ch not in VALID_CHANNELS]
    if unknown:
        bad = ", ".join(repr(u) for u in unknown)
        raise ConfigError(
            f"Invalid config value for notify.channels: unknown channel(s) {bad}.",
            hint="Valid channels: telegram, ntfy.",
        )
    return items


def validate_value(key: str, value: object) -> object:
    """Validate type and allowed range for `key`, returning the normalized value."""
    hint = f"Fix it with `teilauto config set {key} <value>` or `teilauto config unset {key}`."

    def _require_int() -> int:
        if isinstance(value, (bool, float)):
            raise ConfigError(
                f"Invalid config value for {key}: expected an integer, got {value!r}.",
                hint=hint,
            )
        return _cast(key, value, int)

    def _require_finite_float() -> float:
        if isinstance(value, bool):
            raise ConfigError(
                f"Invalid config value for {key}: expected a number, got {value!r}.",
                hint=hint,
            )
        num = _cast(key, value, float)
        if not math.isfinite(num):
            raise ConfigError(
                f"Invalid config value for {key}: must be a finite number, got {value!r}.",
                hint=hint,
            )
        return num

    if key == "location.lat":
        num = _require_finite_float()
        if not (-90.0 <= num <= 90.0):
            raise ConfigError(
                f"Invalid config value for {key}: {num} must be between -90 and 90.",
                hint=hint,
            )
        return num
    if key == "location.lng":
        num = _require_finite_float()
        if not (-180.0 <= num <= 180.0):
            raise ConfigError(
                f"Invalid config value for {key}: {num} must be between -180 and 180.",
                hint=hint,
            )
        return num
    if key == "location.radius_m":
        num = _require_int()
        if num < 1:
            raise ConfigError(
                f"Invalid config value for {key}: {num} must be >= 1.",
                hint=hint,
            )
        return num
    if key == "defaults.min_fuel":
        num = _require_finite_float()
        if not (0.0 <= num <= 100.0):
            raise ConfigError(
                f"Invalid config value for {key}: {num} must be between 0 and 100.",
                hint=hint,
            )
        return num
    if key == "defaults.window_min":
        num = _require_int()
        if num < 1:
            raise ConfigError(
                f"Invalid config value for {key}: {num} must be >= 1.",
                hint=hint,
            )
        return num
    if key == "defaults.interval_sec":
        num = _require_int()
        if num < MIN_INTERVAL_SEC:
            raise ConfigError(
                f"Invalid config value for {key}: {num} must be >= {MIN_INTERVAL_SEC}.",
                hint=hint,
            )
        return num
    if key == "notify.channels":
        return _normalize_channels(value)
    if key in ("api.key", "api.prov_id"):
        if value is None and key == "api.key":
            return ""
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise ConfigError(f"Invalid config value for {key}: expected a string.", hint=hint)
        text = str(value).strip()
        if not text and key == "api.key":
            return ""  # empty means: pick the key from api.prov_id
        if not text:
            raise ConfigError(f"Invalid config value for {key}: must not be empty.", hint=hint)
        # Both values are sent in HTTP headers or bodies that httpx encodes as ASCII.
        if not re.fullmatch(r"[\x21-\x7e]+", text):
            raise ConfigError(
                f"Invalid config value for {key}: only printable ASCII without spaces.",
                hint=hint,
            )
        return text
    default = get_value(DEFAULTS, key)
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ConfigError(
                f"Invalid config value for {key}: expected a boolean, got {value!r}.",
                hint=hint,
            )
        return value
    if isinstance(default, str):
        if value is None:
            return ""
        if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        if not isinstance(value, str):
            raise ConfigError(
                f"Invalid config value for {key}: expected a string, got {value!r}.",
                hint=hint,
            )
        return value
    return value


def _merged(path: Path | None = None) -> dict:
    merged = copy.deepcopy(DEFAULTS)

    def deep_update(base: dict, extra: dict, prefix: str = "") -> None:
        for name, value in extra.items():
            dotted = f"{prefix}{name}"
            if isinstance(base.get(name), dict):
                if not isinstance(value, dict):
                    raise ConfigError(
                        f"Invalid config section {dotted!r}: expected a table, got {value!r}.",
                        hint="Fix the config file or delete it to start fresh "
                        "(`teilauto config path` shows its location).",
                    )
                deep_update(base[name], value, f"{dotted}.")
            else:
                base[name] = value

    deep_update(merged, read_raw(path))
    for key in KNOWN_KEYS:
        env_name = "TEILAUTO_" + key.replace(".", "_").upper()
        raw = os.getenv(env_name)
        if raw is None:
            continue
        default = get_value(DEFAULTS, key)
        value: object
        if isinstance(default, bool):
            value = raw.strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(default, list):
            value = _split_list(raw)
        elif isinstance(default, float):
            value = _cast(key, raw, float)
        elif isinstance(default, int):
            value = _cast(key, raw, int)
        else:
            value = raw
        set_value(merged, key, value)
    return merged


def effective_config(path: Path | None = None) -> dict[str, object]:
    merged = _merged(path)
    return {key: validate_value(key, get_value(merged, key)) for key in KNOWN_KEYS}


@dataclass(frozen=True)
class Settings:
    lat: float
    lng: float
    radius_m: int
    min_fuel: float
    window_min: int
    interval_sec: int
    prov_id: str
    api_key: str
    channels: tuple[str, ...]
    tg_chat_id: str
    ntfy_topic: str
    ntfy_server: str

    @property
    def request_api_key(self) -> str:
        """`api.key` when set, else the app key that fits `api.prov_id`."""
        return self.api_key or default_api_key(self.prov_id)


def load_settings(path: Path | None = None) -> Settings:
    effective = effective_config(path)
    return Settings(
        lat=effective["location.lat"],
        lng=effective["location.lng"],
        radius_m=effective["location.radius_m"],
        min_fuel=effective["defaults.min_fuel"],
        window_min=effective["defaults.window_min"],
        interval_sec=effective["defaults.interval_sec"],
        prov_id=effective["api.prov_id"],
        api_key=effective["api.key"],
        channels=tuple(effective["notify.channels"]),
        tg_chat_id=effective["notify.telegram.chat_id"],
        ntfy_topic=effective["notify.ntfy.topic"],
        ntfy_server=effective["notify.ntfy.server"],
    )
