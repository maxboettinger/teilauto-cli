from __future__ import annotations

import json

import httpx

from teilauto.api.client import BASE_URL, UMBRELLA_API_KEY, WEBSITE_API_KEY
from teilauto.cli import cli


def test_providers_list_no_login_needed(runner, isolated_config, respx_mock, providers_json):
    route = respx_mock.get(f"{BASE_URL}/providers").mock(
        return_value=httpx.Response(200, json=providers_json)
    )
    result = runner.invoke(cli, ["providers", "list"])
    assert result.exit_code == 0, result.output
    assert "teilAuto Neckar-Alb" in result.output
    params = route.calls.last.request.url.params
    assert params["action"] == "CUSTOMER_LOGIN"
    assert params["expand"] == "remark"


def test_providers_list_marks_configured_provider(
    runner, isolated_config, respx_mock, providers_json
):
    respx_mock.get(f"{BASE_URL}/providers").mock(
        return_value=httpx.Response(200, json=providers_json)
    )
    result = runner.invoke(cli, ["providers", "list"])
    assert result.exit_code == 0, result.output
    marked = [line for line in result.output.splitlines() if "✓" in line]
    assert len(marked) == 1
    assert "118" in marked[0]  # the default api.prov_id


def test_providers_list_json(runner, isolated_config, respx_mock, providers_json):
    respx_mock.get(f"{BASE_URL}/providers").mock(
        return_value=httpx.Response(200, json=providers_json)
    )
    result = runner.invoke(cli, ["providers", "list", "--json"])
    assert result.exit_code == 0, result.output
    ids = [p["id"] for p in json.loads(result.output)]
    assert ids == ["1", "19", "118"]


def test_providers_list_uses_default_umbrella_key(
    runner, isolated_config, respx_mock, providers_json
):
    route = respx_mock.get(f"{BASE_URL}/providers").mock(
        return_value=httpx.Response(200, json=providers_json)
    )
    result = runner.invoke(cli, ["providers", "list"])
    assert result.exit_code == 0, result.output
    assert route.calls.last.request.headers["x-api-key"] == UMBRELLA_API_KEY


def test_providers_list_honors_api_key_config(
    runner, isolated_config, respx_mock, providers_json, monkeypatch
):
    monkeypatch.setenv("TEILAUTO_API_KEY", "custom-key-123")
    route = respx_mock.get(f"{BASE_URL}/providers").mock(
        return_value=httpx.Response(200, json=providers_json)
    )
    result = runner.invoke(cli, ["providers", "list"])
    assert result.exit_code == 0, result.output
    assert route.calls.last.request.headers["x-api-key"] == "custom-key-123"


def test_providers_list_empty(runner, isolated_config, respx_mock):
    respx_mock.get(f"{BASE_URL}/providers").mock(return_value=httpx.Response(200, json=[]))
    result = runner.invoke(cli, ["providers", "list"])
    assert result.exit_code == 0, result.output
    assert "No login-eligible operators" in result.output


def test_providers_list_renders_markup_in_names_literally(runner, isolated_config, respx_mock):
    respx_mock.get(f"{BASE_URL}/providers").mock(
        return_value=httpx.Response(200, json=[{"id": "7", "abbrev": "X", "name": "[red]Y[/red]"}])
    )
    result = runner.invoke(cli, ["providers", "list"])
    assert result.exit_code == 0, result.output
    assert "[red]Y[/red]" in result.output


def test_providers_list_rejects_malformed_responses(runner, isolated_config, respx_mock):
    from teilauto.api.errors import ApiError

    for body in ({"error": "x"}, ["a"], [{"name": "no id"}]):
        respx_mock.get(f"{BASE_URL}/providers").mock(return_value=httpx.Response(200, json=body))
        result = runner.invoke(cli, ["providers", "list"])
        assert isinstance(result.exception, ApiError), body


def test_cars_list_for_default_operator_uses_website_key(
    runner, isolated_config, respx_mock, poi_json
):
    poi = respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(
        return_value=httpx.Response(200, json=poi_json)
    )
    respx_mock.get(f"{BASE_URL}/bookingproposals").mock(return_value=httpx.Response(200, json=[]))
    runner.invoke(cli, ["cars", "list", "--json"])
    assert poi.calls.last.request.headers["x-api-key"] == WEBSITE_API_KEY


def test_login_for_other_operator_uses_umbrella_key(
    runner, isolated_config, respx_mock, token_json, monkeypatch
):
    monkeypatch.setenv("TEILAUTO_API_PROV_ID", "19")
    route = respx_mock.post(f"{BASE_URL}/tokens").mock(
        return_value=httpx.Response(200, json=token_json)
    )
    result = runner.invoke(cli, ["auth", "login"], input="12345\nsecret\n")
    assert result.exit_code == 0, result.output
    request = route.calls.last.request
    assert request.headers["x-api-key"] == UMBRELLA_API_KEY
    assert json.loads(request.content)["provId"] == "19"
