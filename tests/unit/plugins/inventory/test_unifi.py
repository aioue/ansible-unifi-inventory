"""Light unit tests for the UniFi inventory plugin (no live controller)."""

from __future__ import annotations

import enum
import json
import ssl
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from ansible.errors import AnsibleError, AnsibleParserError
from ansible.inventory.data import InventoryData
from ansible.parsing.dataloader import DataLoader

from ansible_collections.aioue.network.plugins.inventory.unifi import (
    InventoryModule,
    _build_outlets,
    _build_poe_ports,
    _installed_version,
    _inventory_value,
    _iter_handler_items,
    _login_rate_limit_message,
    _set_optional_hostvar,
    _summarize_uplink,
    aiohttp_connector_ssl,
    aiounifi_configuration_ssl_context,
    mac_to_hostname,
    sanitize_group_name,
    sanitize_hostname,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("My Network", "my_network"),
        ("SSID-2.4GHz", "ssid_2_4ghz"),
        ("already_clean", "already_clean"),
        ("UPPER", "upper"),
    ],
)
def test_sanitize_group_name(raw: str, expected: str) -> None:
    assert sanitize_group_name(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Living Room TV", "Living_Room_TV"),
        ("no-spaces", "no-spaces"),
    ],
)
def test_sanitize_hostname(raw: str, expected: str) -> None:
    assert sanitize_hostname(raw) == expected


def test_empty_friendly_name_falls_back_to_mac() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(name="📺")

    hostname, unifi_name = plugin._resolve_client_hostname("AA:BB:CC:DD:EE:FF", client, "name")

    assert hostname == "aa-bb-cc-dd-ee-ff"
    assert unifi_name == "📺"


def test_mac_to_hostname() -> None:
    assert mac_to_hostname("AA:BB:CC:DD:EE:FF") == "aa-bb-cc-dd-ee-ff"


@pytest.mark.parametrize(
    ("validate_certs", "expected"),
    [
        (True, None),
        (False, False),
    ],
)
def test_aiohttp_connector_ssl(validate_certs: bool, expected) -> None:
    assert aiohttp_connector_ssl(validate_certs) is expected


def test_aiohttp_connector_ssl_false_with_ca_bundle_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/etc/ssl/certs/ca-certificates.crt")
    monkeypatch.setenv("SSL_CERT_FILE", "/etc/ssl/certs/ca-certificates.crt")

    assert aiohttp_connector_ssl(False) is False


def test_aiounifi_configuration_ssl_context() -> None:
    assert aiounifi_configuration_ssl_context(False) is False
    enabled = aiounifi_configuration_ssl_context(True)
    assert isinstance(enabled, ssl.SSLContext)


@patch("ansible_collections.aioue.network.plugins.inventory.unifi.HAS_AIOUNIFI", True)
@patch("ansible_collections.aioue.network.plugins.inventory.unifi.Controller")
@patch("ansible_collections.aioue.network.plugins.inventory.unifi.OriginLockedClientSession")
@patch("ansible_collections.aioue.network.plugins.inventory.unifi.aiohttp.TCPConnector")
def test_fetch_passes_ssl_false_to_tcp_connector_with_ca_bundle_env(
    mock_tcp_connector: MagicMock,
    mock_session_cls: MagicMock,
    mock_controller_cls: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/etc/ssl/certs/ca-certificates.crt")
    monkeypatch.setenv("SSL_CERT_FILE", "/etc/ssl/certs/ca-certificates.crt")

    connector_kwargs: dict[str, object] = {}

    def capture_connector(**kwargs: object) -> MagicMock:
        connector_kwargs.update(kwargs)
        return MagicMock()

    mock_tcp_connector.side_effect = capture_connector

    plugin = InventoryModule()
    plugin.url = "https://192.168.1.1"
    plugin.username = ""
    plugin.password = ""
    plugin.token = "test-token"
    plugin.totp_secret = ""

    plugin._fetch_handler_records = AsyncMock()
    controller = mock_controller_cls.return_value
    controller.connectivity.check_unifi_os = AsyncMock()
    controller.connectivity.is_unifi_os = True
    controller.clients = SimpleNamespace(items=lambda: [])
    controller.devices = SimpleNamespace(items=lambda: [])
    controller.clients.update = AsyncMock()
    controller.devices.update = AsyncMock()
    controller.request = AsyncMock(return_value={"data": []})

    session = MagicMock()
    session.close = AsyncMock()
    session.cookie_jar.update_cookies = MagicMock()
    mock_session_cls.return_value = session

    options = {
        "validate_certs": False,
        "api_timeout": 30,
        "site": "default",
        "include_devices": True,
        "exclude_clients": True,
        "exclude_devices": False,
        "last_seen_minutes": 30,
        "hostname": "name",
    }

    with patch.object(plugin, "get_option", side_effect=options.get):
        plugin._run_async(plugin._fetch_from_controller())

    assert connector_kwargs.get("ssl") is False
    plugin._fetch_handler_records.assert_awaited_once_with(controller, controller.devices)


def test_inventory_value_serializes_enum() -> None:
    class SampleState(enum.IntEnum):
        CONNECTED = 1

    assert _inventory_value(SampleState.CONNECTED) == "CONNECTED"


def test_inventory_value_serializes_nested_structures() -> None:
    class PortState(enum.IntEnum):
        UP = 1

    payload = {
        "ports": [{"state": PortState.UP, "power": "4.5"}],
        "count": 2,
    }
    result = _inventory_value(payload)
    assert result == {"ports": [{"state": "UP", "power": "4.5"}], "count": 2}
    json.dumps(result)


@pytest.mark.parametrize(
    ("error", "expected_substring"),
    [
        (Exception("429 Too Many Requests"), None),
        (
            Exception('{"code":"AUTHENTICATION_FAILED_LIMIT_REACHED"}'),
            "rate limit",
        ),
        (Exception("403 Forbidden"), None),
    ],
)
def test_login_rate_limit_message(error: Exception, expected_substring: str | None) -> None:
    message = _login_rate_limit_message(error)
    if expected_substring is None:
        assert message is None
    else:
        assert message is not None
        assert expected_substring in message.lower()


def test_summarize_uplink_strips_counters() -> None:
    uplink = {
        "type": "wire",
        "up": True,
        "speed": 1000,
        "uplink_mac": "aa:bb:cc:dd:ee:00",
        "rx_bytes": 999999,
        "tx_packets": 12345,
    }

    summary = _summarize_uplink(uplink)

    assert summary == {
        "type": "wire",
        "up": True,
        "speed": 1000,
        "uplink_mac": "aa:bb:cc:dd:ee:00",
    }
    assert "rx_bytes" not in summary


def test_build_outlets_summarizes_relay_state() -> None:
    device = SimpleNamespace(
        outlet_table=[
            {
                "index": 1,
                "name": "WAN",
                "relay_state": True,
                "cycle_enabled": False,
            }
        ]
    )

    outlets = _build_outlets(device)

    assert outlets == [
        {
            "index": 1,
            "name": "WAN",
            "relay_state": True,
            "cycle_enabled": False,
            "outlet_caps": None,
        }
    ]


def test_build_poe_ports_filters_non_poe_ports() -> None:
    device = SimpleNamespace(
        port_table=[
            {"port_idx": 1, "name": "Port 1", "port_poe": False, "poe_enable": False},
            {
                "port_idx": 2,
                "name": "Port 2",
                "port_poe": True,
                "poe_enable": True,
                "poe_mode": "auto",
                "poe_power": "4.50",
                "poe_voltage": "48.00",
                "poe_good": True,
                "up": True,
                "is_uplink": False,
            },
        ]
    )

    ports = _build_poe_ports(device)

    assert len(ports) == 1
    assert ports[0]["port_idx"] == 2
    assert ports[0]["poe_mode"] == "auto"
    assert ports[0]["poe_power"] == "4.50"
    json.dumps(ports)


def test_inventory_value_serializes_strenum() -> None:
    class DeviceType(enum.StrEnum):
        ACCESS_POINT = "uap"

    result = _inventory_value(DeviceType.ACCESS_POINT)

    assert result == "uap"
    assert isinstance(result, str)
    json.dumps(result)


def test_login_rate_limit_message_handles_authentication_rate_limit_error() -> None:
    try:
        from aiounifi.errors import AuthenticationRateLimitError
    except ImportError:
        pytest.skip("aiounifi AuthenticationRateLimitError not available")

    message = _login_rate_limit_message(AuthenticationRateLimitError("limited"))

    assert message is not None
    assert "rate limit" in message.lower()


def test_template_option_resolves_jinja() -> None:
    plugin = InventoryModule()
    plugin.templar = SimpleNamespace(  # ty: ignore[invalid-assignment]  # stands in for Templar
        is_template=lambda value: "{{" in value,
        template=lambda value: "resolved-secret" if "password" in value else value,
    )

    with patch.object(plugin, "get_option", return_value="{{ vault_password }}"):
        assert plugin._template_option("password") == "resolved-secret"


def test_template_option_returns_plain_value() -> None:
    plugin = InventoryModule()

    with patch.object(plugin, "get_option", return_value="plain-password"):
        assert plugin._template_option("password") == "plain-password"


@pytest.mark.parametrize(
    ("mode", "client_attrs", "expected_hostname", "expected_unifi_name"),
    [
        ("mac", {}, "aa-bb-cc-dd-ee-ff", None),
        ("name", {"name": "Living Room TV"}, "Living_Room_TV", "Living Room TV"),
        (
            "name",
            {"oui": "Apple Inc"},
            "Apple_Inc_ddeeff",
            None,
        ),
    ],
)
def test_resolve_client_hostname(
    mode: str,
    client_attrs: dict,
    expected_hostname: str,
    expected_unifi_name: str | None,
) -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(**client_attrs)
    mac = "aa:bb:cc:dd:ee:ff"

    hostname, unifi_name = plugin._resolve_client_hostname(mac, client, mode)

    assert hostname == expected_hostname
    assert unifi_name == expected_unifi_name


@pytest.mark.parametrize(
    ("client_attrs", "expected_hostname", "expected_unifi_name"),
    [
        # A blank name must not hide the DHCP hostname behind it.
        ({"name": "   ", "hostname": "tank.local", "oui": "Apple Inc"}, "tank.local", "tank.local"),
        ({"name": "", "hostname": "\t", "display_name": "Den TV"}, "Den_TV", "Den TV"),
        ({"name": None, "hostname": None, "alias": " ", "friendly_name": "Fridge"}, "Fridge", "Fridge"),
        ({"name": 5, "hostname": "box"}, "box", "box"),
        ({"name": "Real", "hostname": "dhcp"}, "Real", "Real"),
        ({"name": "  ", "hostname": " ", "oui": "Apple Inc"}, "Apple_Inc_ddeeff", None),
    ],
)
def test_resolve_client_hostname_skips_blank_names(
    client_attrs: dict, expected_hostname: str, expected_unifi_name: str | None
) -> None:
    plugin = InventoryModule()

    hostname, unifi_name = plugin._resolve_client_hostname("aa:bb:cc:dd:ee:ff", SimpleNamespace(**client_attrs), "name")

    assert hostname == expected_hostname
    assert unifi_name == expected_unifi_name


def test_resolve_device_hostname_skips_blank_name() -> None:
    plugin = InventoryModule()
    device = SimpleNamespace(name="   ", model="USW24")

    hostname, unifi_name = plugin._resolve_device_hostname("aa:bb:cc:dd:ee:ff", device, "name")

    assert hostname == "USW24_ddeeff"
    assert unifi_name is None


def test_build_client_host_includes_extended_client_fields() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip="192.168.1.50",
        raw={"ip": "192.168.1.50"},
        name="nas-server",
        hostname="tank.local",
        device_name="tank",
        fixed_ip="192.168.1.148",
        first_seen=1_600_000_000,
        association_time=1_699_000_000,
        latest_association_time=1_699_500_000,
        is_wired=True,
        switch_depth=2,
        wired_rate_mbps=1000,
        oui="Example Vendor",
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is not None
    assert host["hostvars"]["fixed_ip"] == "192.168.1.148"
    assert host["hostvars"]["unifi_hostname"] == "tank.local"
    assert host["hostvars"]["wired_rate_mbps"] == 1000


def test_build_client_host_includes_guest_and_firmware_flags() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip="192.168.1.50",
        raw={"ip": "192.168.1.50"},
        name="Guest Phone",
        is_wired=False,
        essid="guest",
        is_guest=True,
        blocked=True,
        firmware_version="1.2.3",
        oui="Example Vendor",
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is not None
    assert host["hostvars"]["is_guest"] is True
    assert host["hostvars"]["blocked"] is True
    assert host["hostvars"]["firmware_version"] == "1.2.3"


def test_build_device_host_serializes_state_and_poe_ports() -> None:
    class DeviceState(enum.IntEnum):
        CONNECTED = 1

    device = SimpleNamespace(
        ip="192.168.1.252",
        name="Office Switch",
        type="usw",
        model="USW24",
        version="7.0.0",
        id="device-1",
        state=DeviceState.CONNECTED,
        adopted=True,
        upgradable=False,
        overheating=False,
        disabled=False,
        uptime=12345,
        uplink_depth=1,
        user_num_sta=8,
        uplink={"type": "wire", "uplink_mac": "aa:bb:cc:dd:ee:00", "rx_bytes": 1},
        system_stats=("12", "34", "12345"),
        port_table=[
            {
                "port_idx": 3,
                "name": "Port 3",
                "port_poe": True,
                "poe_enable": True,
                "poe_mode": "auto",
                "poe_power": "15.4",
                "poe_voltage": "48.0",
                "poe_good": True,
                "up": True,
                "is_uplink": False,
            }
        ],
    )

    plugin = InventoryModule()

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_device_host("aa:bb:cc:dd:ee:ff", device)

    assert host is not None
    assert host["hostname"] == "Office_Switch"
    assert host["hostvars"]["state"] == "CONNECTED"
    assert host["hostvars"]["client_count"] == 8
    assert host["hostvars"]["cpu_percent"] == "12"
    assert host["hostvars"]["uplink"] == {
        "type": "wire",
        "uplink_mac": "aa:bb:cc:dd:ee:00",
    }
    assert "device_state_connected" in host["groups"]
    assert len(host["hostvars"]["poe_ports"]) == 1
    assert "unifi_poe_powered" in host["groups"]
    json.dumps(host["hostvars"])


def test_build_device_host_skips_devices_without_ip() -> None:
    plugin = InventoryModule()
    device = SimpleNamespace(ip=None, name="Offline AP", type="uap", model="U6", version="1")

    with patch.object(plugin, "get_option", return_value="name"):
        assert plugin._build_device_host("aa:bb:cc:dd:ee:ff", device) is None


def test_populate_inventory_serializes_enum_hostvars() -> None:
    class DeviceState(enum.IntEnum):
        CONNECTED = 1

    hosts = [
        {
            "hostname": "switch",
            "hostvars": {
                "ansible_host": "192.168.1.10",
                "state": DeviceState.CONNECTED,
                "poe_ports": [{"poe_mode": "auto", "poe_good": True}],
            },
            "groups": ["unifi_devices", "unifi_usw"],
        }
    ]

    plugin = InventoryModule()
    plugin.inventory = InventoryData()

    def fake_get_option(key):
        return {
            "strict": False,
            "filters": None,
            "compose": {},
            "groups": {},
            "keyed_groups": [],
        }.get(key)

    with patch.object(plugin, "get_option", side_effect=fake_get_option):
        plugin._populate_inventory(hosts)

    vars = plugin.inventory.hosts["switch"].get_vars()
    assert vars["state"] == "CONNECTED"
    json.dumps(vars)


def test_verify_file_accepts_unifi_yml(tmp_path: Path) -> None:
    plugin = InventoryModule()
    inventory_file = tmp_path / "unifi.yml"
    inventory_file.write_text("plugin: aioue.network.unifi\n", encoding="utf-8")

    with patch(
        "ansible.plugins.inventory.BaseInventoryPlugin.verify_file",
        return_value=True,
    ):
        assert plugin.verify_file(str(inventory_file)) is True


def test_verify_file_accepts_plugin_directive(tmp_path: Path) -> None:
    plugin = InventoryModule()
    inventory_file = tmp_path / "inventory.yaml"
    inventory_file.write_text(
        "plugin: aioue.network.unifi\nurl: https://example.test\n",
        encoding="utf-8",
    )

    with patch(
        "ansible.plugins.inventory.BaseInventoryPlugin.verify_file",
        return_value=True,
    ):
        assert plugin.verify_file(str(inventory_file)) is True


def test_verify_file_rejects_suffix_lookalikes(tmp_path: Path) -> None:
    plugin = InventoryModule()
    inventory_file = tmp_path / "myunifi.yml"
    inventory_file.write_text("all:\n  hosts:\n    localhost:\n", encoding="utf-8")

    with patch(
        "ansible.plugins.inventory.BaseInventoryPlugin.verify_file",
        return_value=True,
    ):
        assert plugin.verify_file(str(inventory_file)) is False

    named = tmp_path / "lab.unifi.yaml"
    named.write_text("plugin: aioue.network.unifi\n", encoding="utf-8")
    with patch(
        "ansible.plugins.inventory.BaseInventoryPlugin.verify_file",
        return_value=True,
    ):
        assert plugin.verify_file(str(named)) is True


def test_verify_file_rejects_unrelated_yaml(tmp_path: Path) -> None:
    plugin = InventoryModule()
    inventory_file = tmp_path / "hosts.yml"
    inventory_file.write_text("all:\n  hosts:\n    localhost:\n", encoding="utf-8")

    with patch(
        "ansible.plugins.inventory.BaseInventoryPlugin.verify_file",
        return_value=True,
    ):
        assert plugin.verify_file(str(inventory_file)) is False


def test_populate_inventory_from_fixture() -> None:
    fixture = Path(__file__).resolve().parents[3] / "fixtures" / "unifi_inventory.yml"
    hosts = [
        {
            "hostname": "phone",
            "hostvars": {
                "ansible_host": "192.168.1.50",
                "mac": "11:22:33:44:55:66",
                "is_wired": False,
                "ssid": "Home WiFi",
            },
            "groups": ["unifi_clients", "unifi_wireless_clients", "ssid_home_wifi"],
        }
    ]

    plugin = InventoryModule()
    plugin.inventory = InventoryData()

    def fake_get_option(key):
        return {
            "strict": False,
            "filters": None,
            "compose": {},
            "groups": {},
            "keyed_groups": [],
        }.get(key)

    with patch.object(plugin, "get_option", side_effect=fake_get_option):
        plugin._populate_inventory(hosts)

    assert "phone" in plugin.inventory.hosts
    assert plugin.inventory.hosts["phone"].get_vars()["ansible_host"] == "192.168.1.50"
    assert "unifi_clients" in plugin.inventory.groups
    assert "phone" in [h.name for h in plugin.inventory.groups["unifi_clients"].hosts]
    loaded = yaml.safe_load(fixture.read_text(encoding="utf-8"))
    assert loaded["plugin"] == "aioue.network.unifi"
    with patch(
        "ansible.plugins.inventory.BaseInventoryPlugin.verify_file",
        return_value=True,
    ):
        assert plugin.verify_file(str(fixture)) is True


@patch(
    "ansible_collections.aioue.network.plugins.inventory.unifi.HAS_AIOUNIFI",
    True,
)
def test_parse_with_mocked_controller(tmp_path: Path) -> None:
    inventory_file = tmp_path / "unifi.yml"
    inventory_file.write_text(
        "\n".join(
            [
                "plugin: aioue.network.unifi",
                "url: https://192.168.1.1",
                "token: test-token",
                "verify_ssl: false",
            ]
        ),
        encoding="utf-8",
    )

    mocked_hosts = [
        {
            "hostname": "laptop",
            "hostvars": {
                "ansible_host": "192.168.1.20",
                "mac": "aa:bb:cc:dd:ee:01",
                "is_wired": True,
                "site": "default",
            },
            "groups": ["unifi_clients", "unifi_wired_clients"],
        }
    ]

    plugin = InventoryModule()
    plugin.inventory = InventoryData()
    loader = DataLoader()

    options = {
        "url": "https://192.168.1.1",
        "token": "test-token",
        "username": "",
        "password": "",
        "cache": False,
        "api_timeout": 30,
        "last_seen_minutes": 30,
        "site": "default",
        "exclude_clients": False,
        "include_devices": False,
        "exclude_devices": False,
        "strict": False,
        "filters": None,
        "compose": {},
        "groups": {},
        "keyed_groups": [],
    }

    def fake_run_async(coro):
        coro.close()
        return mocked_hosts

    with patch.object(plugin, "_read_config_data"):
        with patch.object(plugin, "get_option", side_effect=options.get):
            plugin.url = options["url"]
            plugin.username = options["username"]
            plugin.password = options["password"]
            plugin.token = options["token"]
            with patch.object(plugin, "_run_async", side_effect=fake_run_async):
                plugin.parse(plugin.inventory, loader, str(inventory_file), cache=False)

    assert "laptop" in plugin.inventory.hosts
    assert plugin.inventory.hosts["laptop"].get_vars()["ansible_host"] == "192.168.1.20"
    assert "unifi_wired_clients" in plugin.inventory.groups


def test_set_optional_hostvar_skips_empty_values() -> None:
    hostvars: dict[str, object] = {"existing": True}

    _set_optional_hostvar(hostvars, "missing", None)
    _set_optional_hostvar(hostvars, "blank", "")
    _set_optional_hostvar(hostvars, "present", "value")

    assert hostvars == {"existing": True, "present": "value"}


def test_summarize_uplink_handles_non_dict() -> None:
    assert _summarize_uplink("wire") == "wire"


def test_build_outlets_returns_empty_when_no_outlets() -> None:
    assert _build_outlets(SimpleNamespace()) == []


def test_iter_handler_items_prefers_items_callable() -> None:
    handler = SimpleNamespace(items=lambda: [("aa:bb:cc:dd:ee:01", SimpleNamespace(mac="aa:bb:cc:dd:ee:01"))])

    assert list(_iter_handler_items(handler)) == [("aa:bb:cc:dd:ee:01", handler.items()[0][1])]


def test_iter_handler_items_ignores_private_items() -> None:
    client = SimpleNamespace(mac="aa:bb:cc:dd:ee:02")
    handler = SimpleNamespace(_items={"aa:bb:cc:dd:ee:02": client})

    with pytest.raises(AnsibleError, match="no supported item iterator"):
        _iter_handler_items(handler)


def test_build_client_host_skips_stale_clients() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip="192.168.1.50",
        raw={"ip": "192.168.1.50"},
        is_wired=True,
    )

    with patch.object(plugin, "get_option", return_value="name"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_100_000,
            last_seen_threshold=3600,
        )

    assert host is None


@pytest.mark.parametrize(
    ("raw", "client_ip", "source"),
    [
        ({"last_ip": "192.168.1.10"}, None, "last_ip"),
        ({"fixed_ip": "192.168.1.10"}, None, "fixed_ip"),
        ({"ip": "", "last_ip": "192.168.1.10"}, "", "last_ip"),
        ({"ip": "", "last_ip": "", "fixed_ip": "192.168.1.10"}, "", "fixed_ip"),
    ],
    ids=["last_ip_only", "fixed_ip_only", "empty_ip_last_ip", "empty_ip_fixed_ip"],
)
def test_build_client_host_uses_last_ip_or_fixed_ip_when_ip_missing(
    raw: dict[str, str],
    client_ip: str | None,
    source: str,
) -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip=client_ip,
        raw=raw,
        name="Study Proxmox",
        is_wired=True,
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is not None
    assert host["hostvars"]["ansible_host"] == "192.168.1.10"
    assert host["hostvars"]["ip"] == "192.168.1.10"
    assert host["hostvars"]["ipv4"] == "192.168.1.10"
    assert host["hostvars"]["address_source"] == source


def test_build_client_host_prefers_ip_over_last_ip_and_fixed_ip() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip="192.168.1.50",
        raw={
            "ip": "192.168.1.50",
            "last_ip": "192.168.1.9",
            "fixed_ip": "192.168.1.148",
        },
        name="server",
        is_wired=True,
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is not None
    assert host["hostvars"]["ansible_host"] == "192.168.1.50"
    assert host["hostvars"]["address_source"] == "ip"


def test_build_client_host_last_ip_beats_fixed_ip() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip=None,
        raw={"last_ip": "192.168.1.10", "fixed_ip": "192.168.1.99"},
        name="server",
        is_wired=True,
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is not None
    assert host["hostvars"]["ansible_host"] == "192.168.1.10"


def test_build_client_host_uses_fixed_ip_attribute_when_raw_missing() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip=None,
        fixed_ip="192.168.1.10",
        raw={},
        name="server",
        is_wired=True,
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is not None
    assert host["hostvars"]["ansible_host"] == "192.168.1.10"


def test_build_client_host_ipv6_only_when_no_ipv4_fields() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip=None,
        raw={"ipv6_addresses": ["2001:db8::1"]},
        name="ipv6-only",
        is_wired=True,
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is not None
    assert host["hostvars"]["ansible_host"] == "2001:db8::1"
    assert host["hostvars"]["ipv6"] == "2001:db8::1"
    assert host["hostvars"]["ipv6_addresses"] == ["2001:db8::1"]
    assert host["hostvars"]["address_source"] == "ipv6"
    assert "ip" not in host["hostvars"]


def test_build_client_host_returns_none_without_any_address() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip=None,
        raw={},
        name="offline",
        is_wired=True,
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is None


def test_build_client_host_stale_client_with_last_ip_only_returns_none() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip=None,
        raw={"last_ip": "192.168.1.10"},
        name="stale",
        is_wired=True,
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_500_000,
            last_seen_threshold=3600,
        )

    assert host is None


def test_build_client_host_wireless_includes_powersave_not_wired_fields() -> None:
    plugin = InventoryModule()
    client = SimpleNamespace(
        last_seen=1_700_000_000,
        ip="192.168.1.50",
        raw={"ip": "192.168.1.50"},
        name="phone",
        is_wired=False,
        essid="home.wifi",
        powersave_enabled=True,
    )

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_client_host(
            "aa:bb:cc:dd:ee:ff",
            client,
            vlan_names={},
            current_time=1_700_000_100,
            last_seen_threshold=3600,
        )

    assert host is not None
    assert host["hostvars"]["powersave_enabled"] is True
    assert "wired_rate_mbps" not in host["hostvars"]
    assert "switch_depth" not in host["hostvars"]


def test_build_device_host_includes_thermal_outlets_and_status_groups() -> None:
    class DeviceState(enum.IntEnum):
        CONNECTED = 1

    device = SimpleNamespace(
        ip="192.168.1.1",
        name="Gateway",
        type="udm",
        model="UDMPRO",
        version="4.0.0",
        id="gw-1",
        state=DeviceState.CONNECTED,
        upgradable=True,
        overheating=True,
        general_temperature=52,
        fan_level=3,
        has_fan=True,
        has_temperature=True,
        last_seen=1_700_000_000,
        supports_led_ring=True,
        led_override="on",
        outlet_table=[{"index": 1, "name": "LAN", "relay_state": True, "cycle_enabled": False}],
        uplink={"type": "wire", "speed": 1000, "uplink_device_name": "ISP"},
        port_table=[],
    )

    plugin = InventoryModule()

    with patch.object(plugin, "get_option", side_effect=lambda key: "name" if key == "hostname" else "default"):
        host = plugin._build_device_host("aa:bb:cc:dd:ee:ff", device)

    assert host is not None
    assert host["hostvars"]["general_temperature"] == 52
    assert host["hostvars"]["has_fan"] is True
    assert host["hostvars"]["outlets"][0]["relay_state"] is True
    assert host["hostvars"]["uplink"]["uplink_device_name"] == "ISP"
    assert "unifi_upgradable" in host["groups"]
    assert "unifi_overheating" in host["groups"]
    assert "unifi_poe_powered" not in host["groups"]
    json.dumps(host["hostvars"])


def test_build_device_host_omits_poe_powered_without_active_ports() -> None:
    device = SimpleNamespace(
        ip="192.168.1.10",
        name="Switch",
        type="usw",
        model="USW24",
        version="1.0.0",
        state=1,
        port_table=[
            {
                "port_idx": 1,
                "name": "Port 1",
                "port_poe": True,
                "poe_enable": True,
                "poe_good": False,
                "poe_power": "0.00",
            }
        ],
    )

    plugin = InventoryModule()

    with patch.object(plugin, "get_option", return_value="name"):
        host = plugin._build_device_host("aa:bb:cc:dd:ee:ff", device)

    assert host is not None
    assert "unifi_poe_powered" not in host["groups"]


def test_template_option_resolves_totp_secret() -> None:
    plugin = InventoryModule()
    plugin.templar = SimpleNamespace(  # ty: ignore[invalid-assignment]  # stands in for Templar
        is_template=lambda value: "{{" in value,
        template=lambda value: "totp-seed" if "totp" in value else value,
    )

    with patch.object(plugin, "get_option", return_value="{{ vault_totp }}"):
        assert plugin._template_option("totp_secret") == "totp-seed"


@patch("ansible_collections.aioue.network.plugins.inventory.unifi.HAS_AIOUNIFI", True)
@patch("ansible_collections.aioue.network.plugins.inventory.unifi.OriginLockedClientSession")
@patch("ansible_collections.aioue.network.plugins.inventory.unifi.Controller")
def test_fetch_from_controller_respects_exclude_clients(
    mock_controller_cls: MagicMock,
    mock_session_cls: MagicMock,
) -> None:
    plugin = InventoryModule()
    plugin.url = "https://192.168.1.1"
    plugin.username = ""
    plugin.password = ""
    plugin.token = "test-token"
    plugin.totp_secret = ""

    recent_last_seen = int(time.time()) - 60

    client = SimpleNamespace(
        last_seen=recent_last_seen,
        ip="192.168.1.20",
        raw={"ip": "192.168.1.20"},
        name="laptop",
        is_wired=True,
    )
    device = SimpleNamespace(
        ip="192.168.1.252",
        name="Office AP",
        type="uap",
        model="U6",
        version="1.0.0",
        port_table=[],
    )

    plugin._fetch_handler_records = AsyncMock()
    controller = mock_controller_cls.return_value
    controller.connectivity.check_unifi_os = AsyncMock()
    controller.connectivity.is_unifi_os = True
    controller.clients = SimpleNamespace(items=lambda: [("aa:bb:cc:dd:ee:01", client)])
    controller.devices = SimpleNamespace(items=lambda: [("aa:bb:cc:dd:ee:02", device)])
    controller.clients.update = AsyncMock()
    controller.devices.update = AsyncMock()
    controller.request = AsyncMock(return_value={"data": []})

    session = MagicMock()
    session.close = AsyncMock()
    session.cookie_jar.update_cookies = MagicMock()
    mock_session_cls.return_value = session

    options = {
        "validate_certs": False,
        "api_timeout": 30,
        "site": "default",
        "include_devices": True,
        "exclude_clients": True,
        "exclude_devices": False,
        "last_seen_minutes": 1440,
        "hostname": "name",
    }

    with patch.object(plugin, "get_option", side_effect=options.get):
        hosts = plugin._run_async(plugin._fetch_from_controller())

    hostnames = [host["hostname"] for host in hosts]
    assert "laptop" not in hostnames
    assert "Office_AP" in hostnames
    plugin._fetch_handler_records.assert_awaited_once_with(controller, controller.devices)
    controller.request.assert_not_called()


@patch("ansible_collections.aioue.network.plugins.inventory.unifi.HAS_AIOUNIFI", True)
@patch("ansible_collections.aioue.network.plugins.inventory.unifi.OriginLockedClientSession")
@patch("ansible_collections.aioue.network.plugins.inventory.unifi.Controller")
def test_fetch_from_controller_respects_exclude_devices(
    mock_controller_cls: MagicMock,
    mock_session_cls: MagicMock,
) -> None:
    plugin = InventoryModule()
    plugin.url = "https://192.168.1.1"
    plugin.username = ""
    plugin.password = ""
    plugin.token = "test-token"
    plugin.totp_secret = ""

    recent_last_seen = int(time.time()) - 60

    client = SimpleNamespace(
        last_seen=recent_last_seen,
        ip="192.168.1.20",
        raw={"ip": "192.168.1.20"},
        name="laptop",
        is_wired=True,
    )
    device = SimpleNamespace(
        ip="192.168.1.252",
        name="Office AP",
        type="uap",
        model="U6",
        version="1.0.0",
        port_table=[],
    )

    plugin._fetch_handler_records = AsyncMock()
    controller = mock_controller_cls.return_value
    controller.connectivity.check_unifi_os = AsyncMock()
    controller.connectivity.is_unifi_os = True
    controller.clients = SimpleNamespace(items=lambda: [("aa:bb:cc:dd:ee:01", client)])
    controller.devices = SimpleNamespace(items=lambda: [("aa:bb:cc:dd:ee:02", device)])
    controller.clients.update = AsyncMock()
    controller.devices.update = AsyncMock()
    controller.request = AsyncMock(return_value={"data": []})

    session = MagicMock()
    session.close = AsyncMock()
    session.cookie_jar.update_cookies = MagicMock()
    mock_session_cls.return_value = session

    options = {
        "validate_certs": False,
        "api_timeout": 30,
        "site": "default",
        "include_devices": True,
        "exclude_clients": False,
        "exclude_devices": True,
        "last_seen_minutes": 1440,
        "hostname": "name",
    }

    with patch.object(plugin, "get_option", side_effect=options.get):
        hosts = plugin._run_async(plugin._fetch_from_controller())

    hostnames = [host["hostname"] for host in hosts]
    assert "laptop" in hostnames
    assert "Office_AP" not in hostnames
    plugin._fetch_handler_records.assert_awaited_once_with(controller, controller.clients)
    controller.request.assert_called_once()


@patch("ansible_collections.aioue.network.plugins.inventory.unifi.HAS_AIOUNIFI", True)
def test_fetch_from_controller_rejects_empty_fetch_selection() -> None:
    plugin = InventoryModule()
    plugin.url = "https://192.168.1.1"
    plugin.username = ""
    plugin.password = ""
    plugin.token = "test-token"
    plugin.totp_secret = ""

    options = {
        "validate_certs": True,
        "api_timeout": 30,
        "site": "default",
        "include_devices": False,
        "exclude_clients": True,
        "exclude_devices": False,
        "last_seen_minutes": 30,
        "hostname": "name",
    }

    with patch.object(plugin, "get_option", side_effect=options.get):
        with pytest.raises(AnsibleError, match="Nothing to fetch"):
            plugin._run_async(plugin._fetch_from_controller())


UNIFI_MODULE = "ansible_collections.aioue.network.plugins.inventory.unifi"


def _parse_without_dependencies(tmp_path: Path) -> None:
    inventory_file = tmp_path / "unifi.yml"
    inventory_file.write_text("plugin: aioue.network.unifi\nurl: https://192.168.1.1\n", encoding="utf-8")
    with patch(f"{UNIFI_MODULE}.BaseInventoryPlugin.parse"):
        InventoryModule().parse(MagicMock(), MagicMock(), str(inventory_file))


def test_parse_hints_install_when_aiounifi_is_missing(tmp_path: Path) -> None:
    with (
        patch(f"{UNIFI_MODULE}.HAS_AIOUNIFI", False),
        patch(f"{UNIFI_MODULE}.AIOUNIFI_IMPORT_ERROR", ModuleNotFoundError("No module named 'aiounifi'")),
        patch(f"{UNIFI_MODULE}._installed_version", return_value=None),
        pytest.raises(AnsibleError, match="pip install aiounifi aiohttp"),
    ):
        _parse_without_dependencies(tmp_path)


def test_parse_reports_incompatible_aiounifi_when_import_fails(tmp_path: Path) -> None:
    versions = {"aiounifi": "999", "aiohttp": "3.14.5"}
    with (
        patch(f"{UNIFI_MODULE}.HAS_AIOUNIFI", False),
        patch(
            f"{UNIFI_MODULE}.AIOUNIFI_IMPORT_ERROR",
            ImportError("cannot import name 'ApiRequest' from 'aiounifi.models.api'"),
        ),
        patch(f"{UNIFI_MODULE}._installed_version", side_effect=versions.get),
        pytest.raises(AnsibleParserError) as excinfo,
    ):
        _parse_without_dependencies(tmp_path)

    message = str(excinfo.value)
    assert "aiounifi 999" in message
    assert "cannot import name 'ApiRequest'" in message
    assert "not compatible" in message
    assert "pip install" not in message


def test_installed_version_returns_none_for_missing_distribution() -> None:
    assert _installed_version("aioue-no-such-distribution") is None
    assert _installed_version("pytest")
