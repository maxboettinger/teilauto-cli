from __future__ import annotations

import pytest

from teilauto.api.errors import ConfigError
from teilauto.core import config as cfg


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("TEILAUTO_CONFIG_DIR", str(tmp_path))
    return tmp_path


def test_defaults_when_no_file(config_home):
    s = cfg.load_settings()
    assert (s.lat, s.lng, s.radius_m) == (51.3455, 12.3821, 500)
    assert s.interval_sec == 120
    assert s.channels == ()
    assert s.ntfy_server == "https://ntfy.sh"
    assert s.prov_id == "118"
    assert s.api_key == ""


def test_env_override_api_key(config_home, monkeypatch):
    monkeypatch.setenv("TEILAUTO_API_KEY", "another-key")
    assert cfg.load_settings().api_key == "another-key"


def test_file_overrides_defaults(config_home):
    data = cfg.read_raw()
    cfg.set_value(data, "location.radius_m", 900)
    cfg.set_value(data, "notify.channels", ["telegram"])
    cfg.set_value(data, "notify.telegram.chat_id", "42")
    cfg.write_raw(data)
    s = cfg.load_settings()
    assert s.radius_m == 900
    assert s.channels == ("telegram",)
    assert s.tg_chat_id == "42"


def test_env_overrides_file(config_home, monkeypatch):
    data = cfg.read_raw()
    cfg.set_value(data, "location.radius_m", 900)
    cfg.write_raw(data)
    monkeypatch.setenv("TEILAUTO_LOCATION_RADIUS_M", "250")
    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "telegram,ntfy")
    s = cfg.load_settings()
    assert s.radius_m == 250
    assert s.channels == ("telegram", "ntfy")


def test_channels_string_becomes_tuple(config_home):
    data = cfg.read_raw()
    cfg.set_value(data, "notify.channels", "telegram")
    cfg.write_raw(data)
    assert cfg.load_settings().channels == ("telegram",)


def test_get_set_unset_roundtrip(config_home):
    data = cfg.read_raw()
    cfg.set_value(data, "defaults.min_fuel", 25.0)
    assert cfg.get_value(data, "defaults.min_fuel") == 25.0
    cfg.unset_value(data, "defaults.min_fuel")
    assert cfg.get_value(data, "defaults.min_fuel") is None


def test_coerce_value():
    assert cfg.coerce_value("true") is True
    assert cfg.coerce_value("42") == 42
    assert cfg.coerce_value("1.5") == 1.5
    assert cfg.coerce_value("a,b") == ["a", "b"]
    assert cfg.coerce_value("hello") == "hello"


def test_effective_config_is_flat(config_home):
    flat = cfg.effective_config()
    assert flat["location.lat"] == 51.3455
    assert "notify.ntfy.server" in flat
    assert set(flat) == set(cfg.KNOWN_KEYS)


def test_config_file_under_config_dir(config_home):
    assert cfg.config_file().parent == config_home


def test_malformed_toml_raises_config_error(config_home):
    from teilauto.api.errors import ConfigError

    (config_home / "config.toml").write_text("not [ valid toml", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid TOML"):
        cfg.read_raw()


def test_env_override_ntfy_server(config_home, monkeypatch):
    monkeypatch.setenv("TEILAUTO_NOTIFY_NTFY_SERVER", "https://ntfy.example.org")
    assert cfg.load_settings().ntfy_server == "https://ntfy.example.org"


def test_channels_empty_string_normalizes_to_empty_tuple(config_home):
    data = cfg.read_raw()
    cfg.set_value(data, "notify.channels", "")
    cfg.write_raw(data)
    assert cfg.load_settings().channels == ()


def test_channels_comma_string_in_toml_normalizes_to_tuple(config_home):
    data = cfg.read_raw()
    cfg.set_value(data, "notify.channels", "telegram, ntfy")
    cfg.write_raw(data)
    assert cfg.load_settings().channels == ("telegram", "ntfy")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("location.lat", 91.0),
        ("location.lat", -91.0),
        ("location.lat", float("nan")),
        ("location.lat", float("inf")),
        ("location.lng", 181.0),
        ("location.lng", float("-inf")),
        ("location.radius_m", 0),
        ("location.radius_m", -5),
        ("defaults.min_fuel", -1.0),
        ("defaults.min_fuel", 101.0),
        ("defaults.min_fuel", float("nan")),
        ("defaults.window_min", 0),
        ("defaults.interval_sec", 0),
        ("defaults.interval_sec", 14),
        ("notify.channels", ["pigeon"]),
        ("notify.channels", [""]),
    ],
)
def test_load_settings_validates_ranges_and_channels(config_home, key, value):
    from teilauto.api.errors import ConfigError

    data = cfg.read_raw()
    cfg.set_value(data, key, value)
    cfg.write_raw(data)
    with pytest.raises(ConfigError, match=key.replace(".", r"\.")):
        cfg.load_settings()


@pytest.mark.parametrize(
    ("env_var", "raw", "key"),
    [
        ("TEILAUTO_LOCATION_LAT", "95", "location.lat"),
        ("TEILAUTO_LOCATION_LAT", "nan", "location.lat"),
        ("TEILAUTO_LOCATION_RADIUS_M", "0", "location.radius_m"),
        ("TEILAUTO_DEFAULTS_MIN_FUEL", "150", "defaults.min_fuel"),
        ("TEILAUTO_DEFAULTS_WINDOW_MIN", "0", "defaults.window_min"),
        ("TEILAUTO_DEFAULTS_INTERVAL_SEC", "5", "defaults.interval_sec"),
        ("TEILAUTO_NOTIFY_CHANNELS", "pigeon", "notify.channels"),
    ],
)
def test_load_settings_validates_env_overrides(config_home, monkeypatch, env_var, raw, key):
    from teilauto.api.errors import ConfigError

    monkeypatch.setenv(env_var, raw)
    with pytest.raises(ConfigError, match=key.replace(".", r"\.")):
        cfg.load_settings()


def test_legacy_toml_int_ids_convert_to_str(config_home):
    from teilauto.api.errors import ConfigError

    (config_home / "config.toml").write_text(
        "[api]\nprov_id = 118\n[notify.telegram]\nchat_id = 987654321\n[notify.ntfy]\ntopic = 0\n",
        encoding="utf-8",
    )
    settings = cfg.load_settings()
    assert settings.prov_id == "118"
    assert settings.tg_chat_id == "987654321"
    assert settings.ntfy_topic == "0"
    assert cfg.effective_config()["api.prov_id"] == "118"
    assert cfg.effective_config()["notify.telegram.chat_id"] == "987654321"

    for bad_toml, key in [
        ("[api]\nprov_id = 1.5\n", "api.prov_id"),
        ("[api]\nprov_id = true\n", "api.prov_id"),
        ("[notify.telegram]\nchat_id = false\n", "notify.telegram.chat_id"),
    ]:
        (config_home / "config.toml").write_text(bad_toml, encoding="utf-8")
        with pytest.raises(ConfigError, match=key.replace(".", r"\.")):
            cfg.load_settings()


def test_invalid_toml_section_shape_raises_config_error(config_home, monkeypatch):
    from teilauto.api.errors import ConfigError

    (config_home / "config.toml").write_text("notify = false\n", encoding="utf-8")
    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "ntfy")
    with pytest.raises(ConfigError, match="notify"):
        cfg.load_settings()

    (config_home / "config.toml").write_text('[notify]\ntelegram = "bad"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match=r"notify\.telegram"):
        cfg.effective_config()


def test_effective_config_rejects_nan(config_home):
    from teilauto.api.errors import ConfigError

    (config_home / "config.toml").write_text("[defaults]\nmin_fuel = nan\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"defaults\.min_fuel"):
        cfg.effective_config()


def test_api_key_follows_prov_id_unless_set(config_home, monkeypatch):
    from teilauto.api.client import PROV_ID, UMBRELLA_API_KEY, WEBSITE_API_KEY

    s = cfg.load_settings()
    assert (s.prov_id, s.request_api_key) == (PROV_ID, WEBSITE_API_KEY)
    monkeypatch.setenv("TEILAUTO_API_PROV_ID", "19")
    assert cfg.load_settings().request_api_key == UMBRELLA_API_KEY
    monkeypatch.setenv("TEILAUTO_API_KEY", "custom")
    assert cfg.load_settings().request_api_key == "custom"


def test_empty_prov_id_is_rejected(config_home, monkeypatch):
    monkeypatch.setenv("TEILAUTO_API_PROV_ID", "  ")
    with pytest.raises(ConfigError, match="must not be empty"):
        cfg.load_settings()


def test_blank_api_key_means_automatic(config_home, monkeypatch):
    monkeypatch.setenv("TEILAUTO_API_KEY", "  ")
    assert cfg.load_settings().api_key == ""


def test_non_ascii_api_key_is_rejected(config_home, monkeypatch):
    monkeypatch.setenv("TEILAUTO_API_KEY", "schlüssel")
    with pytest.raises(ConfigError, match="printable ASCII"):
        cfg.load_settings()
