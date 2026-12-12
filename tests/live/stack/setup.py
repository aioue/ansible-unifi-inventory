"""Set up a fresh UniFi OS Server for the live suite.

Usage: setup.py account | setup.py site

account  Creates the owner account. The first-run wizard is two API calls, made
         here so a purged stack comes back up without anyone opening a browser.
         A console that is already set up refuses the first call, which this
         reports as success so `stack.sh up` can be re-run. No login.

site     Logs in once as that account, creates what the clients in clients.json
         need, and waits until the controller lists every device and client.
         That is a VLAN 10 network named Servers (the wired client is on VLAN
         10) and a WLAN named live-ssid: the controller ignores stations an
         access point reports on an SSID it has no WLAN for. Both are created
         only when missing. The wait matters after a restart, when the devices
         reconnect a while before the controller lists their clients again.

Reads UNIFI_LIVE_URL, UNIFI_LIVE_USERNAME and UNIFI_LIVE_PASSWORD.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from client import Console

HERE = Path(__file__).resolve().parent

SITE = "/proxy/network/api/s/default"
NETWORK = {
    "name": "Servers",
    "purpose": "corporate",
    "networkgroup": "LAN",
    "vlan_enabled": True,
    "vlan": 10,
    "ip_subnet": "192.0.2.1/24",
    "dhcpd_enabled": False,
    "enabled": True,
}
SSID = "live-ssid"


def create_wizard_account(console: Console, username: str, password: str) -> int:
    # The console answers on / minutes before the service behind /api/setup is up.
    status, body = console.call_when_ready("POST", "/api/setup/start", {"sendTrace": False, "type": "webui"})
    if status in (401, 403):
        print("console already set up")
        return 0
    if status != 200 or not body.get("setupId"):
        print(f"setup/start answered {status}: {body}", file=sys.stderr)
        return 1

    status, body = console.call_when_ready(
        "POST",
        "/api/setup",
        {
            "name": "live-test",
            "timezone": "Etc/UTC",
            "optimizeNetwork": False,
            "sendDiagnostics": False,
            "newAccount": True,
            "advancedSetup": {"mode": "dhcp"},
            "username": username,
            "password": password,
            # The wizard's own default (its country picker's code for the United States).
            "country": 840,
            "setupId": body["setupId"],
            "raid": "raid5",
        },
    )
    if status != 200 and "already setup" in str(body).lower():
        print("console already set up")
        return 0
    if status != 200:
        print(f"setup answered {status}: {body}", file=sys.stderr)
        return 1
    print(f"created the owner account {username}")
    return 0


def rows(console: Console, path: str) -> list[dict]:
    status, body = console.call_when_ready("GET", SITE + path)
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"GET {path} answered {status}: {body}")
    return body["data"]


def create(console: Console, path: str, document: dict) -> None:
    status, body = console.call("POST", SITE + path, document)
    if status != 200:
        raise RuntimeError(f"POST {path} answered {status}: {body}")
    print(f"created {path.rsplit('/', 1)[-1]} {document['name']}")


def configure_site(console: Console) -> None:
    networks = rows(console, "/rest/networkconf")
    if not any(network.get("name") == NETWORK["name"] for network in networks):
        create(console, "/rest/networkconf", NETWORK)
    if any(wlan.get("name") == SSID for wlan in rows(console, "/rest/wlanconf")):
        return
    default_lan = next(
        network
        for network in networks
        if network.get("purpose") == "corporate" and network.get("name") != NETWORK["name"]
    )
    _status, ap_groups = console.call("GET", "/proxy/network/v2/api/site/default/apgroups")
    create(
        console,
        "/rest/wlanconf",
        {
            "name": SSID,
            "enabled": True,
            "security": "wpapsk",
            "wpa_mode": "wpa2",
            "wpa_enc": "ccmp",
            "x_passphrase": "not-a-secret-ssid",
            "networkconf_id": default_lan["_id"],
            "usergroup_id": rows(console, "/rest/usergroup")[0]["_id"],
            "ap_group_ids": [group["_id"] for group in ap_groups],
            "ap_group_mode": "all",
            "wlan_band": "both",
        },
    )


def wait_for_fleet(console: Console, timeout: float = 300.0) -> None:
    """Wait until every device is connected and every client is listed."""
    devices = {device["mac"] for device in json.loads((HERE / "devices.json").read_text())}
    clients = {client["mac"] for client in json.loads((HERE / "clients.json").read_text())}
    deadline = time.monotonic() + timeout
    while True:
        connected = {device["mac"] for device in rows(console, "/stat/device") if device.get("state") == 1}
        listed = {client["mac"] for client in rows(console, "/stat/sta")}
        missing = (devices - connected) | (clients - listed)
        if not missing:
            print("every device is connected and every client is listed")
            return
        if time.monotonic() > deadline:
            raise RuntimeError(
                f"the controller does not list these devices or clients: {sorted(missing)}; "
                "after editing devices.json, run stack.sh down, then stack.sh up"
            )
        time.sleep(5)


def main() -> int:
    console = Console(os.environ["UNIFI_LIVE_URL"])
    username = os.environ["UNIFI_LIVE_USERNAME"]
    password = os.environ["UNIFI_LIVE_PASSWORD"]
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    if step == "account":
        return create_wizard_account(console, username, password)
    if step != "site":
        print("usage: setup.py account | setup.py site", file=sys.stderr)
        return 2
    status, body = console.call_when_ready("POST", "/api/auth/login", {"username": username, "password": password})
    if status in (401, 403):
        print(
            f"the console refused {username} ({status}): its owner password is not the one in .env, which happens "
            "when .env was deleted or `up` ran from another checkout; run stack.sh purge, then stack.sh up",
            file=sys.stderr,
        )
        return 1
    if status != 200:
        print(f"login answered {status}: {body}", file=sys.stderr)
        return 1
    try:
        configure_site(console)
        wait_for_fleet(console)
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
