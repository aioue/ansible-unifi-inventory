"""switch_name and ap_name: naming the device a client is connected to."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from ansible_collections.aioue.network.plugins.inventory.unifi import InventoryModule, _uplink_names

UNIFI_MODULE = "ansible_collections.aioue.network.plugins.inventory.unifi"
SWITCH_MAC = "aa:bb:cc:00:00:01"
AP_MAC = "aa:bb:cc:00:00:02"
NAMES = {SWITCH_MAC: "Core Switch", AP_MAC: "Office AP"}


def build(client_fields, uplink_names):
    plugin = InventoryModule()
    client = SimpleNamespace(last_seen=1_700_000_000, ip="192.0.2.50", raw={}, name="laptop", **client_fields)
    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        return plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            {},
            1_700_000_100,
            3600,
            uplink_names,
        )


def test_wired_client_gets_switch_name_and_group() -> None:
    host = build({"is_wired": True, "sw_mac": SWITCH_MAC.upper()}, NAMES)
    assert host["hostvars"]["switch_name"] == "Core Switch"
    assert "ap_name" not in host["hostvars"]
    assert "switch_core_switch" in host["groups"]
    assert host["group_sources"]["switch_core_switch"] == ["Core Switch"]


def test_wireless_client_gets_ap_name_and_group() -> None:
    host = build({"is_wired": False, "ap_mac": AP_MAC, "essid": "Home"}, NAMES)
    assert host["hostvars"]["ap_name"] == "Office AP"
    assert "switch_name" not in host["hostvars"]
    assert "ap_office_ap" in host["groups"]
    assert host["group_sources"]["ap_office_ap"] == ["Office AP"]


@pytest.mark.parametrize(
    ("fields", "uplink_names"),
    [
        # Unmatched: the uplink MAC is not in the device list.
        ({"is_wired": True, "sw_mac": "aa:bb:cc:00:00:99"}, NAMES),
        ({"is_wired": False, "ap_mac": "aa:bb:cc:00:00:99"}, NAMES),
        # Missing: the client reports no uplink MAC.
        ({"is_wired": True}, NAMES),
        ({"is_wired": False}, NAMES),
        # A wireless client is not named after a switch MAC, nor a wired one after an AP.
        ({"is_wired": True, "ap_mac": AP_MAC}, NAMES),
        ({"is_wired": False, "sw_mac": SWITCH_MAC}, NAMES),
        # Resolution off or the device list unavailable.
        ({"is_wired": True, "sw_mac": SWITCH_MAC}, None),
        ({"is_wired": False, "ap_mac": AP_MAC}, {}),
    ],
)
def test_unmatched_or_missing_uplink_leaves_names_unset(fields, uplink_names) -> None:
    host = build(fields, uplink_names)
    assert "switch_name" not in host["hostvars"]
    assert "ap_name" not in host["hostvars"]
    assert not any(group.startswith(("switch_", "ap_")) for group in host["groups"])


def test_uplink_names_sanitize_like_network_groups() -> None:
    host = build({"is_wired": True, "sw_mac": SWITCH_MAC}, {SWITCH_MAC: "Rack 2 / USW-Pro"})
    assert host["hostvars"]["switch_name"] == "Rack 2 / USW-Pro"
    assert "switch_rack_2___usw_pro" in host["groups"]


def test_uplink_names_map_skips_unnamed_malformed_and_ambiguous_rows() -> None:
    names = _uplink_names(
        [
            ("AA:BB:CC:00:00:01", "Core Switch"),
            ("aa:bb:cc:00:00:02", ""),
            ("aa:bb:cc:00:00:03", "   "),
            ("aa:bb:cc:00:00:04", None),
            (None, "No MAC"),
            ("aa:bb:cc:00:00:05", 42),
            ("aa:bb:cc:00:00:06", "First"),
            ("AA:BB:CC:00:00:06", "Second"),
            ("aa:bb:cc:00:00:07", "Same"),
            ("aa:bb:cc:00:00:07", "Same"),
            ("aa:bb:cc:00:00:08", "One"),
            ("aa:bb:cc:00:00:08", "Two"),
            ("aa:bb:cc:00:00:08", "One"),
        ]
    )
    assert names == {"aa:bb:cc:00:00:01": "Core Switch", "aa:bb:cc:00:00:07": "Same"}


def fetch(options, devices_response=None, request_error=None):
    """Run _fetch_from_controller against a mocked controller with one wired client."""
    plugin = InventoryModule()
    plugin.url = "https://192.168.1.1"
    plugin.username = plugin.password = plugin.totp_secret = ""
    plugin.token = "test-token"
    plugin.display = MagicMock()
    client = SimpleNamespace(
        last_seen=int(time.time()) - 60,
        ip="192.168.1.20",
        raw={"ip": "192.168.1.20"},
        name="laptop",
        is_wired=True,
        sw_mac=SWITCH_MAC,
    )
    device = SimpleNamespace(
        ip="192.168.1.2", name="Core Switch", type="usw", model="USM8P", version="1.0.0", port_table=[]
    )
    device_request = object()

    async def request(api_request):
        if api_request is device_request:
            if request_error is not None:
                raise request_error
            return devices_response
        return {"data": []}

    settings = {
        "validate_certs": False,
        "api_timeout": 30,
        "site": "default",
        "include_devices": False,
        "exclude_clients": False,
        "exclude_devices": False,
        "last_seen_minutes": 1440,
        "hostname": "name",
        "resolve_uplink_names": True,
    } | options
    with (
        patch(f"{UNIFI_MODULE}.HAS_AIOUNIFI", True),
        patch(f"{UNIFI_MODULE}.Controller") as controller_cls,
        patch(f"{UNIFI_MODULE}.OriginLockedClientSession") as session_cls,
        patch.object(plugin, "get_option", side_effect=settings.get),
    ):
        plugin._fetch_handler_records = AsyncMock()
        controller = controller_cls.return_value
        controller.connectivity.check_unifi_os = AsyncMock()
        controller.connectivity.is_unifi_os = True
        controller.clients = SimpleNamespace(items=lambda: [("aa:bb:cc:dd:ee:01", client)])
        controller.devices = SimpleNamespace(items=lambda: [(SWITCH_MAC, device)], api_request=device_request)
        controller.request = AsyncMock(side_effect=request)
        session_cls.return_value.close = AsyncMock()
        hosts = plugin._run_async(plugin._fetch_from_controller())
    device_reads = [call for call in controller.request.await_args_list if call.args[0] is device_request]
    return plugin, hosts, device_reads


def by_hostname(hosts):
    return {host["hostname"]: host for host in hosts}


def test_names_without_include_devices_add_no_device_hosts() -> None:
    _plugin, hosts, device_reads = fetch({}, {"data": [{"mac": SWITCH_MAC.upper(), "name": "Core Switch"}]})
    assert set(by_hostname(hosts)) == {"laptop"}
    assert by_hostname(hosts)["laptop"]["hostvars"]["switch_name"] == "Core Switch"
    assert len(device_reads) == 1


def test_names_with_include_devices_reuse_the_device_handler() -> None:
    plugin, hosts, device_reads = fetch({"include_devices": True})
    assert set(by_hostname(hosts)) == {"laptop", "Core_Switch"}
    assert by_hostname(hosts)["laptop"]["hostvars"]["switch_name"] == "Core Switch"
    # The names come from the device fetch that builds the device hosts, not a second read.
    assert device_reads == []
    assert plugin._fetch_handler_records.await_count == 2


@pytest.mark.parametrize("options", [{"resolve_uplink_names": False}, {"exclude_devices": True}])
def test_disabled_or_excluded_resolution(options) -> None:
    _plugin, hosts, device_reads = fetch(options, {"data": [{"mac": SWITCH_MAC, "name": "Core Switch"}]})
    named = "switch_name" in by_hostname(hosts)["laptop"]["hostvars"]
    # exclude_devices drops device hosts, not the name lookup.
    assert named is (options.get("resolve_uplink_names") is not False)
    assert len(device_reads) == (1 if named else 0)


def test_exclude_clients_skips_the_name_lookup() -> None:
    _plugin, hosts, device_reads = fetch({"include_devices": True, "exclude_clients": True})
    assert set(by_hostname(hosts)) == {"Core_Switch"}
    assert device_reads == []


@pytest.mark.parametrize("response", [None, {"meta": {}}, {"data": "not a list"}, []])
def test_invalid_device_list_warns_and_continues(response) -> None:
    plugin, hosts, _device_reads = fetch({}, response)
    assert "switch_name" not in by_hostname(hosts)["laptop"]["hostvars"]
    plugin.display.warning.assert_called_once()
    assert "invalid response" in plugin.display.warning.call_args.args[0]


def test_failed_device_list_warns_and_continues() -> None:
    from aiounifi.errors import ResponseError

    plugin, hosts, _device_reads = fetch({}, request_error=ResponseError("boom"))
    assert "switch_name" not in by_hostname(hosts)["laptop"]["hostvars"]
    message = plugin.display.warning.call_args.args[0]
    assert "Unable to fetch UniFi device names (ResponseError)" in message
    assert "boom" not in message
