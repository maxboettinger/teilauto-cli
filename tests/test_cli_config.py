from __future__ import annotations

import json

import httpx

from conftest import plain_words
from teilauto.api.errors import ConfigError
from teilauto.cli import cli
from teilauto.core import config as cfg
from teilauto.core import tokenstore


def test_config_set_get_roundtrip(runner, isolated_config):
    assert runner.invoke(cli, ["config", "set", "location.radius_m", "900"]).exit_code == 0
    result = runner.invoke(cli, ["config", "get", "location.radius_m"])
    assert result.exit_code == 0
    assert result.output.strip() == "900"


def test_config_list_json_shows_effective(runner, isolated_config):
    runner.invoke(cli, ["config", "set", "location.radius_m", "900"])
    result = runner.invoke(cli, ["config", "list", "--json"])
    data = json.loads(result.output)
    assert data["location.radius_m"] == 900
    assert data["location.lat"] == 51.3455  # default still present


def test_config_unknown_key_fails(runner, isolated_config):
    result = runner.invoke(cli, ["config", "set", "nope.nope", "1"])
    assert result.exit_code != 0


def test_config_unset(runner, isolated_config):
    runner.invoke(cli, ["config", "set", "location.radius_m", "900"])
    assert runner.invoke(cli, ["config", "unset", "location.radius_m"]).exit_code == 0
    result = runner.invoke(cli, ["config", "get", "location.radius_m"])
    assert result.output.strip() == "500"  # back to default


def test_config_path(runner, isolated_config):
    result = runner.invoke(cli, ["config", "path"])
    assert result.exit_code == 0
    assert str(isolated_config) in result.output


def test_bot_token_goes_to_secret_store_not_toml(runner, isolated_config):
    result = runner.invoke(cli, ["config", "set", "notify.telegram.bot_token", "TOK123"])
    assert result.exit_code == 0, result.output
    config_toml = isolated_config / "config.toml"
    assert "TOK123" not in (config_toml.read_text() if config_toml.exists() else "")
    assert tokenstore.load_secret(tokenstore.TG_BOT_TOKEN_KEY) == "TOK123"


def test_notify_test_no_channels(runner, isolated_config):
    result = runner.invoke(cli, ["notify", "test"])
    assert result.exit_code != 0


def test_notify_test_sends(runner, isolated_config, respx_mock, monkeypatch):
    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "ntfy")
    monkeypatch.setenv("TEILAUTO_NOTIFY_NTFY_TOPIC", "t")
    route = respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(200))
    result = runner.invoke(cli, ["notify", "test"])
    assert result.exit_code == 0, result.output
    assert route.called
    assert "ntfy" in result.output


def test_config_set_rejects_bad_type(runner, isolated_config):
    result = runner.invoke(cli, ["config", "set", "location.lat", "abc"])
    assert result.exit_code != 0
    config_toml = isolated_config / "config.toml"
    if config_toml.exists():
        assert "lat" not in config_toml.read_text()


def test_config_unset_recovers_from_broken_value(runner, isolated_config):
    (isolated_config / "config.toml").write_text('[location]\nlat = "abc"\n')
    result = runner.invoke(cli, ["config", "unset", "location.lat"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(cli, ["config", "get", "location.lat"])
    assert result.output.strip() == "51.3455"


def test_broken_config_surfaces_as_config_error_no_traceback(runner, isolated_config):
    (isolated_config / "config.toml").write_text('[location]\nlat = "abc"\n')
    result = runner.invoke(cli, ["cars", "list"])
    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert "Traceback" not in (result.stderr or "")
    assert isinstance(result.exception, ConfigError)


def test_config_set_numeric_string_converted_to_str_for_str_default(runner, isolated_config):
    result = runner.invoke(cli, ["config", "set", "notify.telegram.chat_id", "42"])
    assert result.exit_code == 0, result.output
    get_result = runner.invoke(cli, ["config", "get", "notify.telegram.chat_id"])
    assert get_result.output.strip() == "42"
    raw = cfg.read_raw(isolated_config / "config.toml")
    assert cfg.get_value(raw, "notify.telegram.chat_id") == "42"
    assert isinstance(cfg.get_value(raw, "notify.telegram.chat_id"), str)


def test_config_get_secret_key_shows_presence_not_value(runner, isolated_config):
    result = runner.invoke(cli, ["config", "get", "notify.telegram.bot_token"])
    assert result.exit_code == 0
    assert result.output.strip() == "(not set)"

    runner.invoke(cli, ["config", "set", "notify.telegram.bot_token", "TOK123"])
    result = runner.invoke(cli, ["config", "get", "notify.telegram.bot_token"])
    assert result.exit_code == 0
    assert result.output.strip() == "(set)"
    assert "TOK123" not in result.output


def test_config_get_secret_honors_env_override(runner, isolated_config, monkeypatch):
    monkeypatch.setenv("TEILAUTO_TG_BOT_TOKEN", "ENV_SECRET_TOK")
    result = runner.invoke(cli, ["config", "get", "notify.telegram.bot_token"])
    assert result.exit_code == 0
    assert result.output.strip() == "(set)"
    assert "ENV_SECRET_TOK" not in result.output


def test_config_set_secret_prompts_when_value_omitted(runner, isolated_config):
    result = runner.invoke(cli, ["config", "set", "notify.telegram.bot_token"], input="PROMPTED\n")
    assert result.exit_code == 0, result.output
    assert tokenstore.load_secret(tokenstore.TG_BOT_TOKEN_KEY) == "PROMPTED"
    assert "PROMPTED" not in result.output


def test_config_set_non_secret_missing_value_is_usage_error(runner, isolated_config):
    result = runner.invoke(cli, ["config", "set", "location.radius_m"])
    assert result.exit_code == 2


def test_config_set_preserves_verbatim_strings(runner, isolated_config):
    for key, val in [
        ("notify.ntfy.topic", "1e5"),
        ("api.prov_id", "0118"),
        ("notify.ntfy.topic", "true"),
    ]:
        res = runner.invoke(cli, ["config", "set", key, val])
        assert res.exit_code == 0, res.output
        raw = cfg.read_raw(isolated_config / "config.toml")
        assert cfg.get_value(raw, key) == val
        assert isinstance(cfg.get_value(raw, key), str)


def test_config_set_channels_parsing_and_validation(runner, isolated_config):
    # Empty string -> empty list
    res = runner.invoke(cli, ["config", "set", "notify.channels", ""])
    assert res.exit_code == 0, res.output
    raw = cfg.read_raw(isolated_config / "config.toml")
    assert cfg.get_value(raw, "notify.channels") == []
    assert cfg.load_settings().channels == ()

    # Single channel -> stored as list, not string
    res = runner.invoke(cli, ["config", "set", "notify.channels", "telegram"])
    assert res.exit_code == 0, res.output
    raw = cfg.read_raw(isolated_config / "config.toml")
    assert cfg.get_value(raw, "notify.channels") == ["telegram"]

    # Unknown channel rejected
    res = runner.invoke(cli, ["config", "set", "notify.channels", "pigeon"])
    assert isinstance(res.exception, ConfigError)


def test_config_set_validates_ranges(runner, isolated_config):
    for key, bad in [
        ("defaults.interval_sec", "0"),
        ("defaults.interval_sec", "14"),
        ("defaults.window_min", "0"),
        ("location.radius_m", "0"),
        ("location.radius_m", "-5"),
        ("location.lat", "95"),
        ("location.lat", "nan"),
        ("defaults.min_fuel", "105"),
    ]:
        res = runner.invoke(cli, ["config", "set", "--", key, bad])
        assert isinstance(res.exception, ConfigError), (key, bad, res.output)
        assert key in str(res.exception)


def test_config_set_and_list_escape_rich_markup(runner, isolated_config):
    res_set = runner.invoke(cli, ["config", "set", "notify.ntfy.topic", "[/green]topic"])
    assert res_set.exit_code == 0, res_set.output
    res_list = runner.invoke(cli, ["config", "list"])
    assert res_list.exit_code == 0, res_list.output
    assert "[/green]topic" in res_list.output


def test_config_list_json_rejects_nan_and_set_unset_repair(runner, isolated_config):
    toml_path = isolated_config / "config.toml"
    toml_path.write_text("[defaults]\nmin_fuel = nan\n", encoding="utf-8")

    res_json = runner.invoke(cli, ["config", "list", "--json"])
    assert isinstance(res_json.exception, ConfigError)
    assert "defaults.min_fuel" in str(res_json.exception)
    assert res_json.stdout == ""

    # Repair with `config set`
    res_set = runner.invoke(cli, ["config", "set", "defaults.min_fuel", "25"])
    assert res_set.exit_code == 0, res_set.output
    res_ok = runner.invoke(cli, ["config", "list", "--json"])
    assert res_ok.exit_code == 0, res_ok.output
    assert json.loads(res_ok.stdout)["defaults.min_fuel"] == 25.0

    # Repair with `config unset`
    toml_path.write_text("[defaults]\nmin_fuel = nan\n", encoding="utf-8")
    res_unset = runner.invoke(cli, ["config", "unset", "defaults.min_fuel"])
    assert res_unset.exit_code == 0, res_unset.output
    res_ok2 = runner.invoke(cli, ["config", "list", "--json"])
    assert res_ok2.exit_code == 0, res_ok2.output
    assert json.loads(res_ok2.stdout)["defaults.min_fuel"] == 0.0


def test_config_set_repairs_non_table_section(runner, isolated_config):
    (isolated_config / "config.toml").write_text("notify = false\n", encoding="utf-8")
    res_list = runner.invoke(cli, ["config", "list"])
    assert isinstance(res_list.exception, ConfigError)

    res_set = runner.invoke(cli, ["config", "set", "notify.channels", "ntfy"])
    assert res_set.exit_code == 0, res_set.output
    assert cfg.load_settings().channels == ("ntfy",)


def test_config_set_help_warns_about_shell_history_and_env(runner, isolated_config):
    result = runner.invoke(cli, ["config", "set", "--help"])
    assert result.exit_code == 0, result.output
    flat = plain_words(result.output)
    assert "shell history" in flat
    assert "prompt" in flat
    assert "TEILAUTO_TG_BOT_TOKEN" in result.output
