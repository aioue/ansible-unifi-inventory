"""The plugin against a real UniFi OS Server and Network application.

The expected devices and clients are read from the stack's own fleet files, so
those cannot drift apart from the assertions. The network and WLAN names
("Servers", "live-ssid") are the ones setup.py creates. Hosts are matched by MAC rather
than by name: the controller names an adopted device after its model ("U7 Pro"),
and a release that changes that default is not a plugin failure.

Each test is one ansible-inventory run, so one login.
"""

from __future__ import annotations

import json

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


def test_session_token_login(live, inventory):
    # The probe's login cookie, so this run makes no login of its own.
    result, _groups, hostvars = inventory(token=live["probe"]["token"])
    assert result.returncode == 0, result.stderr
    assert set(by_mac(hostvars)) == set(CLIENTS)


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


# Last, because a refused login counts against the console's login rate limit.
def test_wrong_password_is_reported_as_a_rejected_login(live, inventory):
    result, _groups, _hostvars = inventory(
        username=live["settings"]["UNIFI_LIVE_USERNAME"], password="not-the-password"
    )
    assert result.returncode != 0
    assert "rejected the login" in result.stderr, result.stderr
