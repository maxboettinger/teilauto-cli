from __future__ import annotations

import httpx
import pytest

from teilauto.api.errors import ConfigError
from teilauto.core.config import Settings
from teilauto.services.notify import (
    NtfyNotifier,
    TelegramNotifier,
    build_notifiers,
    send_all,
)


def _settings(**kw) -> Settings:
    base = dict(
        lat=51.0,
        lng=12.0,
        radius_m=500,
        min_fuel=0.0,
        window_min=30,
        interval_sec=120,
        prov_id="118",
        api_key="test-key",
        channels=(),
        tg_chat_id="",
        ntfy_topic="",
        ntfy_server="https://ntfy.sh",
    )
    base.update(kw)
    return Settings(**base)


def test_telegram_sends(respx_mock):
    route = respx_mock.post("https://api.telegram.org/botTOK/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    TelegramNotifier("TOK", "42").send("Title", "Body")
    body = route.calls.last.request.content.decode()
    assert "chat_id=42" in body
    assert "Title" in body


def test_ntfy_sends_title_header(respx_mock):
    route = respx_mock.post("https://ntfy.sh/my-topic").mock(return_value=httpx.Response(200))
    NtfyNotifier("https://ntfy.sh", "my-topic").send("Car booked", "VW Polo")
    req = route.calls.last.request
    assert req.headers["title"] == "Car booked"
    assert req.content == b"VW Polo"


def test_build_notifiers_from_settings(monkeypatch):
    monkeypatch.setenv("TEILAUTO_TG_BOT_TOKEN", "TOK")
    notifiers = build_notifiers(
        _settings(channels=("telegram", "ntfy"), tg_chat_id="42", ntfy_topic="t")
    )
    assert [n.name for n in notifiers] == ["telegram", "ntfy"]


def test_build_notifiers_missing_telegram_config(monkeypatch):
    monkeypatch.delenv("TEILAUTO_TG_BOT_TOKEN", raising=False)
    monkeypatch.setattr("teilauto.services.notify.base.load_secret", lambda name: None)
    with pytest.raises(ConfigError, match=r"[Tt]elegram"):
        build_notifiers(_settings(channels=("telegram",), tg_chat_id="42"))


def test_build_notifiers_unknown_channel():
    with pytest.raises(ConfigError, match="pigeon"):
        build_notifiers(_settings(channels=("pigeon",)))


def test_send_all_isolates_failures(respx_mock):
    respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(500))
    errors = send_all([NtfyNotifier("https://ntfy.sh", "t")], "x", "y")
    assert len(errors) == 1
    assert "ntfy" in errors[0]


def test_send_all_never_leaks_telegram_token(respx_mock):
    respx_mock.post("https://api.telegram.org/botSECRET123/sendMessage").mock(
        return_value=httpx.Response(400, json={"ok": False})
    )
    errors = send_all([TelegramNotifier("SECRET123", "42")], "t", "m")
    assert len(errors) == 1
    assert "SECRET123" not in errors[0]
    assert "400" in errors[0]


def test_send_all_never_leaks_secrets_on_transport_errors(respx_mock):
    respx_mock.post("https://api.telegram.org/botSECRET123/sendMessage").mock(
        side_effect=httpx.ConnectError(
            "failed connecting to https://api.telegram.org/botSECRET123/sendMessage"
        )
    )
    respx_mock.post("https://ntfy.example.org/secret-topic-99").mock(
        side_effect=httpx.ReadTimeout("timeout on https://ntfy.example.org/secret-topic-99")
    )
    tg = TelegramNotifier("SECRET123", "42")
    ntfy = NtfyNotifier("https://ntfy.example.org", "secret-topic-99")
    try:
        errors = send_all([tg, ntfy], "t", "m")
        assert len(errors) == 2
        assert "SECRET123" not in errors[0]
        assert "ConnectError" in errors[0]
        assert "secret-topic-99" not in errors[1]
        assert "ntfy.example.org" not in errors[1]
        assert "ReadTimeout" in errors[1]
    finally:
        tg.close()
        ntfy.close()


def test_notifiers_reuse_and_close_httpx_client(respx_mock):
    from teilauto.services.notify import close_all

    respx_mock.post("https://api.telegram.org/botTOK/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(200))

    tg = TelegramNotifier("TOK", "42")
    ntfy = NtfyNotifier("https://ntfy.sh", "t")
    tg.send("A", "1")
    client_tg = tg._client
    tg.send("B", "2")
    assert tg._client is client_tg

    ntfy.send("A", "1")
    client_ntfy = ntfy._client
    ntfy.send("B", "2")
    assert ntfy._client is client_ntfy

    close_all([tg, ntfy])
    assert client_tg.is_closed
    assert client_ntfy.is_closed


def test_build_notifiers_missing_telegram_hint_points_to_prompt_or_env(monkeypatch):
    monkeypatch.delenv("TEILAUTO_TG_BOT_TOKEN", raising=False)
    monkeypatch.setattr("teilauto.services.notify.base.load_secret", lambda name: None)
    with pytest.raises(ConfigError) as exc_info:
        build_notifiers(_settings(channels=("telegram",), tg_chat_id="42"))
    hint = exc_info.value.hint or ""
    assert "<token>" not in hint
    assert "TEILAUTO_TG_BOT_TOKEN" in hint
    assert "prompt" in hint.lower()


def test_telegram_token_never_reaches_info_logs(respx_mock, caplog):
    import logging

    token = "999888:SYNTHETIC_SECRET_TOKEN_XYZ"
    respx_mock.post(f"https://api.telegram.org/bot{token}/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    with caplog.at_level(logging.INFO):
        TelegramNotifier(token, "42").send("Title", "Body")
    assert caplog.records  # httpx logged the request at INFO
    assert token not in caplog.text
    assert "SYNTHETIC_SECRET_TOKEN_XYZ" not in caplog.text
    for record in caplog.records:
        assert "SYNTHETIC_SECRET_TOKEN_XYZ" not in record.getMessage()


def test_telegram_splits_large_batch_at_line_boundaries(respx_mock):
    from urllib.parse import parse_qs

    route = respx_mock.post("https://api.telegram.org/botTOK/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    title = "60 CityFlitzers available"
    lines = [
        f"🚗 Car-{i:02d} (L-TA {1000 + i}) — 80% fuel — Very Long Leipzig Street Name Number {i}"
        for i in range(60)
    ]
    assert len(title) + 1 + len("\n".join(lines)) > 4096

    TelegramNotifier("TOK", "42").send(title, "\n".join(lines))
    assert route.call_count >= 2

    received_lines: list[str] = []
    for call in route.calls:
        text = parse_qs(call.request.content.decode())["text"][0]
        assert len(text) <= 4096
        assert text.startswith(f"{title}\n")
        received_lines.extend(text.split("\n")[1:])
    assert received_lines == lines


@pytest.mark.parametrize("status", [301, 302, 307])
def test_notifiers_reject_3xx_redirects(respx_mock, status):
    respx_mock.post("https://api.telegram.org/botTOK/sendMessage").mock(
        return_value=httpx.Response(status, headers={"Location": "https://example.org"})
    )
    respx_mock.post("https://ntfy.sh/t").mock(
        return_value=httpx.Response(status, headers={"Location": "https://example.org"})
    )
    with pytest.raises(RuntimeError, match=str(status)):
        TelegramNotifier("TOK", "42").send("t", "m")
    with pytest.raises(RuntimeError, match=str(status)):
        NtfyNotifier("https://ntfy.sh", "t").send("t", "m")


@pytest.mark.parametrize("status", [200, 201, 204])
def test_notifiers_accept_2xx(respx_mock, status):
    respx_mock.post("https://api.telegram.org/botTOK/sendMessage").mock(
        return_value=httpx.Response(status)
    )
    respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(status))
    TelegramNotifier("TOK", "42").send("t", "m")
    NtfyNotifier("https://ntfy.sh", "t").send("t", "m")
