"""API key authentication: options, conflicts, transport and secrecy, without a live controller."""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from aiounifi.errors import (
    Forbidden,
    LoginRequired,
    NoPermission,
    RequestError,
    ResponseError,
    ServiceUnavailable,
    TwoFaTokenRequired,
)
from ansible.errors import AnsibleError
from ansible.inventory.data import InventoryData
from ansible.parsing.dataloader import DataLoader
from ansible.plugins.loader import inventory_loader

from ansible_collections.aioue.network.plugins.inventory.unifi import InventoryModule, OriginLockedClientSession

MODULE = "ansible_collections.aioue.network.plugins.inventory.unifi"
KEY = "k3y-Sup3rS3cretValue"
OTHER = {
    "token": "token-secret-value",
    "username": "admin-name-value",
    "password": "password-secret-value",
    "totp_secret": "TOTPSECRETVALUE",
}


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in [name for name in os.environ if name.startswith("UNIFI_")]:
        monkeypatch.delenv(name)


@pytest.fixture
def plugin():
    result = inventory_loader.get("aioue.network.unifi")
    result.inventory = InventoryData()
    return result


@pytest.fixture
def write(tmp_path):
    path = tmp_path / "inventory.unifi.yml"

    def write(**settings):
        path.write_text(
            yaml.safe_dump({"plugin": "aioue.network.unifi", "url": "https://controller.example"} | settings)
        )
        return path

    return write


def parse(plugin, path, cache=False):
    plugin.parse(InventoryData(), DataLoader(), str(path), cache=cache)


def test_api_key_from_the_inventory_file_is_the_only_credential(plugin, write):
    fetch = AsyncMock(return_value=[])
    with patch.object(plugin, "_fetch_from_controller", fetch):
        parse(plugin, write(api_key=KEY))
    fetch.assert_awaited_once()
    assert plugin.api_key == KEY
    assert (plugin.token, plugin.username, plugin.password, plugin.totp_secret) == ("", "", "", "")


def test_api_key_from_the_environment(plugin, write, monkeypatch):
    monkeypatch.setenv("UNIFI_API_KEY", KEY)
    fetch = AsyncMock(return_value=[])
    with patch.object(plugin, "_fetch_from_controller", fetch):
        parse(plugin, write())
    assert plugin.api_key == KEY


def test_api_key_is_templated_like_the_other_credentials(plugin, write):
    fetch = AsyncMock(return_value=[])
    with patch.object(plugin, "_fetch_from_controller", fetch):
        parse(plugin, write(api_key="{{ 'a' ~ 'b' ~ 'c123' }}"))
    assert plugin.api_key == "abc123"


@pytest.mark.parametrize("name", sorted(OTHER))
def test_api_key_with_another_credential_in_the_file_is_an_error(plugin, write, name):
    fetch = AsyncMock(return_value=[])
    with patch.object(plugin, "_fetch_from_controller", fetch):
        with pytest.raises(AnsibleError) as raised:
            parse(plugin, write(api_key=KEY, **{name: OTHER[name]}))
    message = str(raised.value)
    assert name in message
    assert all(other not in message for other in OTHER if other != name)
    assert KEY not in message and OTHER[name] not in message
    fetch.assert_not_called()


@pytest.mark.parametrize("name", sorted(OTHER))
def test_api_key_with_another_credential_in_the_environment_is_an_error(plugin, write, monkeypatch, name):
    monkeypatch.setenv("UNIFI_API_KEY", KEY)
    monkeypatch.setenv(f"UNIFI_{name.upper()}", OTHER[name])
    fetch = AsyncMock(return_value=[])
    with patch.object(plugin, "_fetch_from_controller", fetch):
        with pytest.raises(AnsibleError) as raised:
            parse(plugin, write())
    message = str(raised.value)
    assert name in message
    assert "environment" in message
    assert KEY not in message and OTHER[name] not in message
    fetch.assert_not_called()


def test_every_conflicting_option_is_named_and_no_value_is_printed(plugin, write):
    with pytest.raises(AnsibleError) as raised:
        parse(plugin, write(api_key=KEY, **OTHER))
    message = str(raised.value)
    assert all(name in message for name in OTHER)
    assert KEY not in message and not any(value in message for value in OTHER.values())


def test_conflict_is_found_without_templating_the_other_options(plugin, write):
    # An unused vault lookup must neither break key authentication nor hide the conflict.
    with pytest.raises(AnsibleError, match="api_key cannot be combined with username, password"):
        parse(plugin, write(api_key=KEY, username="{{ missing_variable }}", password="{{ lookup('vault') }}"))


def test_empty_other_credentials_do_not_conflict(plugin, write):
    fetch = AsyncMock(return_value=[])
    with patch.object(plugin, "_fetch_from_controller", fetch):
        parse(plugin, write(api_key=KEY, token="", username="", password=""))
    fetch.assert_awaited_once()


def test_authentication_required_mentions_api_key(plugin, write):
    with pytest.raises(AnsibleError, match="provide api_key, token or username\\+password"):
        parse(plugin, write())


@pytest.mark.parametrize("bad", ["key\n", "two words", "tab\tkey", "kéy"])
def test_malformed_api_key_is_rejected_without_echoing_it(plugin, write, bad):
    with pytest.raises(AnsibleError) as raised:
        parse(plugin, write(api_key=bad))
    assert "api_key must be" in str(raised.value)
    assert "leaked" not in str(raised.value)


def test_api_key_is_not_part_of_the_cache_fingerprint_or_cache_entry(plugin, write, tmp_path):
    cache = {"cache": True, "cache_plugin": "jsonfile", "cache_connection": str(tmp_path / "cache")}
    fetch = AsyncMock(return_value=[])
    with patch.object(plugin, "_fetch_from_controller", fetch):
        path = write(api_key=KEY, **cache)
        parse(plugin, path, cache=True)
        plugin.update_cache_if_changed()
        first = plugin._cache_fingerprint()
        entry = plugin._cache[plugin.get_cache_key(str(path))]
        assert KEY not in json.dumps(entry) and KEY not in first
        for cached in (tmp_path / "cache").iterdir():
            assert KEY not in cached.read_text()
        # A different key reads the same cache: the fingerprint holds no key material.
        parse(plugin, write(api_key="another-key-value", **cache), cache=True)
        assert plugin._cache_fingerprint() == first
        assert fetch.await_count == 1


def controller_for_fetch(mock_controller_cls, **connectivity):
    controller = mock_controller_cls.return_value
    controller.connectivity.check_unifi_os = AsyncMock()
    controller.connectivity.is_unifi_os = True
    controller.connectivity.login = AsyncMock()
    controller.clients = SimpleNamespace(items=lambda: [], api_request=None)
    controller.devices = SimpleNamespace(items=lambda: [], api_request=None)
    controller.request = AsyncMock(return_value={"data": []})
    for name, value in connectivity.items():
        setattr(controller.connectivity, name, value)
    return controller


def key_plugin(**changes):
    plugin = InventoryModule()
    plugin.url = "https://192.168.1.1"
    plugin.api_key = KEY
    plugin.token = plugin.username = plugin.password = plugin.totp_secret = ""
    plugin.display = MagicMock()
    for name, value in changes.items():
        setattr(plugin, name, value)
    options = {
        "validate_certs": False,
        "api_timeout": 30,
        "site": "default",
        "include_devices": False,
        "exclude_clients": False,
        "exclude_devices": False,
        "last_seen_minutes": 30,
        "hostname": "name",
        "strict_records": True,
    }
    plugin.get_option = lambda option, hostvars=None: options.get(option)
    return plugin


def session_for_fetch(mock_session_cls):
    session = MagicMock()
    session.close = AsyncMock()
    mock_session_cls.return_value = session
    return session


@patch(f"{MODULE}.HAS_AIOUNIFI", True)
@patch(f"{MODULE}.Controller")
@patch(f"{MODULE}.OriginLockedClientSession")
def test_fetch_sends_the_key_as_a_session_header_and_never_logs_in(mock_session_cls, mock_controller_cls):
    plugin = key_plugin()
    controller = controller_for_fetch(mock_controller_cls, can_retry_login=True)
    plugin._fetch_handler_records = AsyncMock()
    session = session_for_fetch(mock_session_cls)

    plugin._run_async(plugin._fetch_from_controller())

    assert mock_session_cls.call_args.kwargs["headers"] == {"X-API-KEY": KEY}
    controller.connectivity.login.assert_not_awaited()
    controller.connectivity.check_unifi_os.assert_awaited_once()
    assert controller.connectivity.can_retry_login is False
    session.cookie_jar.update_cookies.assert_not_called()
    config = mock_controller_cls.call_args.args[0]
    assert (config.username, config.password, config.totp_secret) == ("", "", None)


@patch(f"{MODULE}.HAS_AIOUNIFI", True)
@patch(f"{MODULE}.Controller")
@patch(f"{MODULE}.OriginLockedClientSession")
def test_fetch_without_a_key_sets_no_header(mock_session_cls, mock_controller_cls):
    plugin = key_plugin(api_key="", token="session")
    controller_for_fetch(mock_controller_cls)
    plugin._fetch_handler_records = AsyncMock()
    session_for_fetch(mock_session_cls)

    plugin._run_async(plugin._fetch_from_controller())

    assert mock_session_cls.call_args.kwargs["headers"] is None


def test_origin_locked_session_accepts_the_key_header():
    async def scenario():
        async with OriginLockedClientSession(headers={"X-API-KEY": KEY}) as session:
            assert session.headers["X-API-KEY"] == KEY
            assert not list(session.cookie_jar)

    asyncio.run(scenario())


FAILURES = [
    LoginRequired(f"Call https://192.168.1.1/proxy/network/x received 401 Unauthorized {KEY}"),
    Forbidden(f"Call https://192.168.1.1/x received 403 Forbidden {KEY}"),
    NoPermission(f"permission denied {KEY}"),
    RequestError(f"Error requesting data from https://192.168.1.1/x: {KEY}"),
    ResponseError(f"Call https://192.168.1.1/x received 500 {KEY}"),
    ServiceUnavailable(f"Call https://192.168.1.1/x received 503 {KEY}"),
    TwoFaTokenRequired(f"MFA {KEY}"),
    TimeoutError(KEY),
]


@pytest.mark.parametrize("stage", ["check_unifi_os", "read"])
@pytest.mark.parametrize("failure", FAILURES, ids=lambda failure: type(failure).__name__)
@patch(f"{MODULE}.asyncio.sleep", new_callable=AsyncMock)
@patch(f"{MODULE}.HAS_AIOUNIFI", True)
@patch(f"{MODULE}.Controller")
@patch(f"{MODULE}.OriginLockedClientSession")
def test_no_failure_with_a_key_carries_the_key_text(mock_session_cls, mock_controller_cls, _sleep, failure, stage):
    plugin = key_plugin()
    controller = controller_for_fetch(mock_controller_cls)
    session_for_fetch(mock_session_cls)
    if stage == "check_unifi_os":
        controller.connectivity.check_unifi_os = AsyncMock(side_effect=failure)
    else:
        controller.request = AsyncMock(side_effect=failure)

    with pytest.raises(AnsibleError) as raised:
        plugin._run_async(plugin._fetch_from_controller())

    error = raised.value
    assert KEY not in str(error) and KEY not in repr(error)
    assert error.__cause__ is None and error.__suppress_context__
    for call in plugin.display.warning.call_args_list:
        assert KEY not in str(call)
    if isinstance(failure, LoginRequired):
        assert "UniFi rejected the API key (401 Unauthorized): check api_key" in str(error)
        assert "not a unifi.ui.com key or a TOKEN cookie" in str(error)
        assert "Authentication failed" not in str(error)
    if isinstance(failure, (Forbidden, NoPermission)):
        assert "UniFi API key is not authorized to read this site's inventory (403 Forbidden)" in str(error)
    controller.connectivity.login.assert_not_awaited()


@patch(f"{MODULE}.HAS_AIOUNIFI", True)
@patch(f"{MODULE}.Controller")
@patch(f"{MODULE}.OriginLockedClientSession")
def test_unauthorized_key_is_not_retried(mock_session_cls, mock_controller_cls):
    plugin = key_plugin()
    controller = controller_for_fetch(mock_controller_cls)
    controller.connectivity.check_unifi_os = AsyncMock(side_effect=LoginRequired("401"))
    session = session_for_fetch(mock_session_cls)

    with pytest.raises(AnsibleError, match="rejected the API key"):
        plugin._run_async(plugin._fetch_from_controller())

    controller.connectivity.check_unifi_os.assert_awaited_once()
    session.close.assert_awaited_once()


def test_token_rejection_points_at_the_api_key_option():
    plugin = key_plugin(api_key="", token="session")
    message = str(plugin._controller_error(LoginRequired("401")))
    assert "Session token expired or invalid" in message
    assert "api_key" in message
    assert "rejected the API key" not in message


def test_password_rejection_message_is_unchanged():
    plugin = key_plugin(api_key="", username="admin", password="secret")
    assert str(plugin._controller_error(LoginRequired("401"))) == (
        "Authentication failed: check username, password, and totp_secret"
    )
