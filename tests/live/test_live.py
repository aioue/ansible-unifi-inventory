"""The plugin against a real UniFi OS Server and Network application.

The expected devices and clients are read from the stack's own fleet files, so
those cannot drift apart from the assertions. The network and WLAN names
("Servers", "live-ssid") are the ones setup.py creates. Hosts are matched by MAC rather
than by name: the controller names an adopted device after its model ("U7 Pro"),
and a release that changes that default is not a plugin failure.

Each test is one ansible-inventory run, so one login. The API key tests make none:
the key is created over the suite's own session.
"""

from __future__ import annotations

import json
import os
import re
import time
import warnings

import pytest
from conftest import STACK

DEVICES = {device["mac"]: device for device in json.loads((STACK / "devices.json").read_text())}
CLIENTS = {client["mac"]: client for client in json.loads((STACK / "clients.json").read_text())}
WIRELESS = next(client for client in CLIENTS.values() if "port" not in client)
WIRED = next(client for client in CLIENTS.values() if "port" in client)
AP = next(device for device in DEVICES.values() if device["model"] == "U7PRO")
SWITCH = next(device for device in DEVICES.values() if device["model"] == "USM8P")


def by_mac(hostvars):
    return {str(host["mac"]): (name, host) for name, host in hostvars.items()}


def members(groups, group):
    return set(groups.get(group, {}).get("hosts", []))


def group_name(name):
    """The plugin's group-name sanitising."""
    return re.sub(r"[^a-z0-9_]", "_", name.lower())


def test_password_login_lists_clients_and_devices_and_builds_groups(live, inventory):
    result, groups, hostvars = inventory(
        username=live["settings"]["UNIFI_LIVE_USERNAME"],
        password=live["settings"]["UNIFI_LIVE_PASSWORD"],
        include_devices=True,
        compose={"live_address": "ip"},
        keyed_groups=[{"key": "type | default('client')", "prefix": "live_kind"}],
        groups={"live_vlan_10": "vlan is defined and vlan == 10"},
    )
    assert result.returncode == 0, result.stderr
    hosts = by_mac(hostvars)
    assert set(hosts) == set(CLIENTS) | set(DEVICES), f"hosts by MAC: {sorted(hosts)}"

    laptop_name, laptop = hosts[WIRELESS["mac"]]
    assert laptop_name == WIRELESS["hostname"]
    assert laptop["ansible_host"] == WIRELESS["ip"]
    assert laptop["live_address"] == WIRELESS["ip"]
    assert laptop["is_wired"] is False
    assert laptop["ssid"] == "live-ssid"

    nas_name, nas = hosts[WIRED["mac"]]
    assert nas_name == WIRED["hostname"]
    assert nas["ansible_host"] == WIRED["ip"]
    assert nas["is_wired"] is True
    assert nas["sw_mac"] == SWITCH["mac"]
    assert nas["switch_port"] == WIRED["port"]
    assert nas["vlan"] == WIRED["vlan"]
    assert nas["network"] == "Servers"

    ap_name, ap = hosts[AP["mac"]]
    switch_name, switch = hosts[SWITCH["mac"]]
    assert (ap["type"], ap["ansible_host"], ap["state"]) == ("uap", AP["ip"], "CONNECTED")
    assert (switch["type"], switch["ansible_host"], switch["state"]) == ("usw", SWITCH["ip"], "CONNECTED")

    assert members(groups, "unifi_clients") == {laptop_name, nas_name}
    assert members(groups, "unifi_wireless_clients") == {laptop_name}
    assert members(groups, "unifi_wired_clients") == {nas_name}
    assert members(groups, "ssid_live_ssid") == {laptop_name}
    assert members(groups, "vlan_10") == {nas_name}
    assert members(groups, "vlan_servers") == {nas_name}
    assert members(groups, "network_servers") == {nas_name}
    assert members(groups, "unifi_devices") == {ap_name, switch_name}
    assert members(groups, "unifi_uap") == {ap_name}
    assert members(groups, "unifi_usw") == {switch_name}
    assert members(groups, "device_state_connected") == {ap_name, switch_name}
    assert members(groups, "live_vlan_10") == {nas_name}
    assert members(groups, "live_kind_uap") == {ap_name}
    assert members(groups, "live_kind_client") == {laptop_name, nas_name}

    # The uplink device's name, whatever the controller called it, from the device fetch above.
    assert nas["switch_name"] == switch["unifi_name"]
    assert laptop["ap_name"] == ap["unifi_name"]
    assert members(groups, f"switch_{group_name(switch['unifi_name'])}") == {nas_name}
    assert members(groups, f"ap_{group_name(ap['unifi_name'])}") == {laptop_name}


def test_session_token_login(live, inventory):
    # The probe's login cookie, so this run makes no login of its own.
    result, _groups, hostvars = inventory(token=live["probe"]["token"])
    assert result.returncode == 0, result.stderr
    hosts = by_mac(hostvars)
    assert set(hosts) == set(CLIENTS)
    # Without include_devices the device list is still read to name each client's uplink.
    assert "Unable to fetch UniFi device names" not in result.stderr
    assert hosts[WIRED["mac"]][1].get("switch_name")
    assert hosts[WIRELESS["mac"]][1].get("ap_name")


def test_password_with_totp_login(live, inventory):
    settings = live["settings"]
    if not all(settings.get(key) for key in ("UNIFI_LIVE_TOTP_USERNAME", "UNIFI_LIVE_TOTP_PASSWORD")):
        pytest.skip(
            "no 2FA account: UniFi OS offers TOTP only to UI.com accounts, which the throwaway console cannot "
            "create; set UNIFI_LIVE_TOTP_USERNAME, UNIFI_LIVE_TOTP_PASSWORD and UNIFI_LIVE_TOTP_SECRET to run it"
        )
    result, _groups, hostvars = inventory(
        username=settings["UNIFI_LIVE_TOTP_USERNAME"],
        password=settings["UNIFI_LIVE_TOTP_PASSWORD"],
        totp_secret=settings.get("UNIFI_LIVE_TOTP_SECRET", ""),
    )
    assert result.returncode == 0, result.stderr
    assert set(by_mac(hostvars)) == set(CLIENTS)


KEYS_ROUTE = "/proxy/users/api/v2"


def first_value(body, *names):
    """Read a field from a UniFi OS answer, which may wrap its payload in "data"."""
    for container in (body, body.get("data") if isinstance(body, dict) else None):
        if isinstance(container, dict):
            for name in names:
                if container.get(name):
                    return container[name]
    return None


def skip_or_fail(reason):
    """Skip, except in CI, where a key that cannot be made must not leave the key tests unrun."""
    if os.environ.get("UNIFI_LIVE_REQUIRED") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


@pytest.fixture(scope="session")
def api_key(live):
    """A Network API key made over the suite's session, and deleted afterwards."""
    console = live["probe"]["console"]
    status, user = console.call("GET", "/api/users/self")
    # The id the web UI uses for the keys route; which field holds it is not documented.
    user_ids = [value for value in (first_value(user, name) for name in ("unique_id", "id", "uuid")) if value]
    if status != 200 or not user_ids:
        skip_or_fail(f"cannot find the console user's id: GET /api/users/self answered {status}")
    answers = []
    for user_id in dict.fromkeys(user_ids):
        status, created = console.call(
            "POST",
            f"{KEYS_ROUTE}/user/{user_id}/keys",
            {"name": "ansible-unifi-inventory-live-test", "expired_at": int(time.time()) + 3600},
        )
        key = first_value(created, "full_api_key")
        if status in (200, 201) and key:
            break
        answers.append(status)
    else:
        skip_or_fail(f"this console does not create API keys over {KEYS_ROUTE}: it answered {answers}")
    key_id = first_value(created, "id", "unique_id")
    yield key
    status, _body = console.call("DELETE", f"{KEYS_ROUTE}/keys/{key_id}")
    if status not in (200, 204):
        warnings.warn(f"the live API key {key_id} was not deleted: the console answered {status}", stacklevel=1)


def test_api_key_lists_the_same_hosts_as_a_login(live, inventory, api_key):
    # Same options as the password test, so the same hosts and groups are expected.
    result, groups, hostvars = inventory(api_key=api_key, include_devices=True)
    assert result.returncode == 0, result.stderr
    assert api_key not in result.stdout + result.stderr
    hosts = by_mac(hostvars)
    assert set(hosts) == set(CLIENTS) | set(DEVICES), f"hosts by MAC: {sorted(hosts)}"
    clients = {name for mac, (name, _host) in hosts.items() if mac in CLIENTS}
    assert members(groups, "unifi_clients") == clients
    assert members(groups, "unifi_wireless_clients") == {hosts[WIRELESS["mac"]][0]}
    assert members(groups, "unifi_wired_clients") == {hosts[WIRED["mac"]][0]}
    assert members(groups, "ssid_live_ssid") == {hosts[WIRELESS["mac"]][0]}
    assert members(groups, "vlan_servers") == {hosts[WIRED["mac"]][0]}
    assert members(groups, "unifi_devices") == {hosts[AP["mac"]][0], hosts[SWITCH["mac"]][0]}
    assert hosts[WIRED["mac"]][1]["switch_port"] == WIRED["port"]


def test_wrong_api_key_is_reported_as_rejected(live, inventory, api_key):
    wrong = "not-a-key-" + api_key[::-1]
    result, _groups, _hostvars = inventory(api_key=wrong)
    assert result.returncode != 0
    assert "rejected the API key" in result.stderr, result.stderr
    assert wrong not in result.stdout + result.stderr
    assert api_key not in result.stdout + result.stderr


def test_wrong_site_is_reported_as_a_missing_site(live, inventory, api_key):
    result, _groups, _hostvars = inventory(api_key=api_key, site="nosuchsite")
    assert result.returncode != 0
    assert "UniFi site 'nosuchsite' was not found" in result.stderr, result.stderr
    assert "Sites this credential can read: " in result.stderr
    assert "rejected the API key" not in result.stderr
    assert api_key not in result.stdout + result.stderr


# Last, because a refused login counts against the console's login rate limit.
def test_wrong_password_is_reported_as_a_rejected_login(live, inventory):
    result, _groups, _hostvars = inventory(
        username=live["settings"]["UNIFI_LIVE_USERNAME"], password="not-the-password"
    )
    assert result.returncode != 0
    assert "rejected the login" in result.stderr, result.stderr
