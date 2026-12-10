from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from click.testing import CliRunner
from keyring.errors import NoKeyringError

from teilauto.core import tokenstore as _tokenstore
from teilauto.core.tokenstore import StoredToken

FIXTURES = Path(__file__).parent / "fixtures"


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def plain_words(output: str) -> str:
    """Help output as lowercase words: ANSI colours and panel borders removed.

    CI forces colour, so rich-click output carries escape codes between words.
    """
    text = _ANSI_RE.sub("", output).replace("│", " ")
    return " ".join(text.lower().split())


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def poi_json():
    return load_fixture("pointsofinterest.json")


def covering_proposals(proposals: list[dict], request) -> list[dict]:
    """Proposals whose timeRange covers the start/end the request asked for.

    Mirrors the live API, which returns ranges covering the requested window.
    """
    start = request.url.params["start"]
    end = request.url.params["end"]
    return [{**p, "timeRange": {"start": start, "end": end}} for p in proposals]


@pytest.fixture
def proposals_json():
    return load_fixture("bookingproposals.json")


@pytest.fixture
def prices_json():
    return load_fixture("prices.json")


@pytest.fixture
def bookings_json():
    return load_fixture("bookings.json")


@pytest.fixture
def bookings_live_json():
    return load_fixture("bookings_live.json")


@pytest.fixture
def bills_json():
    return load_fixture("bills.json")


@pytest.fixture
def token_json():
    return load_fixture("token.json")


@pytest.fixture
def providers_json():
    return load_fixture("providers.json")


@pytest.fixture
def unavailabilities_json():
    return load_fixture("unavailabilities.json")


class _NoKeyring:
    def set_password(self, *a):
        raise NoKeyringError("no keyring in tests")

    def get_password(self, *a):
        raise NoKeyringError("no keyring in tests")

    def delete_password(self, *a):
        raise NoKeyringError("no keyring in tests")


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    monkeypatch.setenv("TEILAUTO_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("TEILAUTO_TOKEN", raising=False)
    monkeypatch.delenv("TEILAUTO_TG_BOT_TOKEN", raising=False)
    monkeypatch.setattr(_tokenstore, "keyring", _NoKeyring())
    return tmp_path


@pytest.fixture
def logged_in(isolated_config):
    _tokenstore.save_token(
        StoredToken(id="tok-abc123", expiry="2099-10-10T00:00:00.000Z", customer_id="cust-9")
    )
    return isolated_config
