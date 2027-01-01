"""Exercise Ansible and aiounifi over HTTPS without access to a real controller."""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import json
import os
import re
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import ansible._internal
import pyotp
import pytest
import yaml
from aiohttp import web
from ansible.module_utils.common.json import get_decoder
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ansible._internal.setup()  # marks this process as a controller so inventory_legacy decodes

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def controller(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    state = SimpleNamespace(
        requests=[],
        logins=0,
        status=200,
        # Status of GET /, which UniFi OS detection reads before any login.
        root_status=200,
        # How many GET / requests answer 503 before root_status applies.
        transient_roots=0,
        login_status=None,
        transient_reads=0,
        malformed=False,
        response_mode="",
        require_totp=False,
        secret="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        token="fixture-session",
        # When set, every request must carry this X-API-KEY header and no session is needed.
        api_key=None,
        seen=[],
        runner=None,
        site=None,
        # Adds a switch to the device list, a wireless client on the AP, and an
        # unmatched sw_mac, for switch_name and ap_name.
        uplinks=False,
        device_status=200,
        # Site names served by /proxy/network/api/self/sites; any other site is unknown.
        sites=["default"],
        # Replaces the site list body when set (to exercise malformed responses).
        sites_body=None,
    )

    async def handle(request):
        state.requests.append((request.method, request.path, request.cookies.get("TOKEN")))
        state.seen.append(
            SimpleNamespace(
                method=request.method,
                path=request.path,
                api_key=request.headers.get("X-API-KEY"),
                cookie=request.headers.get("Cookie"),
            )
        )
        if state.api_key is not None and request.headers.get("X-API-KEY") != state.api_key:
            return web.json_response({}, status=401)
        if request.path == "/":
            if state.transient_roots:
                state.transient_roots -= 1
                return web.Response(text="starting", status=503)
            if state.root_status != 200:
                return web.Response(text="not found", status=state.root_status)
            return web.Response(text="UniFi OS")
        if request.path == "/api/auth/login":
            state.logins += 1
            payload = await request.json()
            if state.login_status is not None:
                return web.json_response({}, status=state.login_status)
            if state.status == 429:
                return web.json_response({"code": "AUTHENTICATION_FAILED_LIMIT_REACHED"}, status=429)
            if payload.get("username") != "test-admin" or payload.get("password") != "test-password":
                return web.json_response({}, status=401)
            if state.require_totp and not pyotp.TOTP(state.secret).verify(
                payload.get("ubic_2fa_token", ""), valid_window=1
            ):
                return web.json_response({"meta": {"rc": "error", "msg": "api.err.Ubic2faTokenRequired"}})
            response = web.json_response({"meta": {"rc": "ok"}})
            response.set_cookie("TOKEN", state.token, secure=True, httponly=True)
            return response
        authenticated = state.api_key is not None or request.cookies.get("TOKEN") == state.token
        if request.path == "/proxy/network/api/self/sites":
            # Not site-scoped: answers for any valid credential.
            if not authenticated:
                return web.json_response({}, status=401)
            if state.status != 200:
                return web.json_response({}, status=state.status)
            if state.sites_body is not None:
                return web.json_response(state.sites_body)
            return web.json_response(
                {"meta": {"rc": "ok"}, "data": [{"name": name, "desc": f"{name} site"} for name in state.sites]}
            )
        site_match = re.match(r"/proxy/network/api/s/([^/]+)/", request.path)
        if site_match and site_match.group(1) not in state.sites:
            # Measured on UniFi Network 11.1.61: an unknown site is a 401, not a 404.
            return web.json_response({"meta": {"rc": "error", "msg": "api.err.NoSiteContext"}, "data": []}, status=401)
        if not request.path.startswith("/proxy/network/api/s/default/"):
            return web.json_response({}, status=404)
        if not authenticated:
            return web.json_response({}, status=401)
        if state.status != 200:
            return web.json_response({}, status=state.status)
        if state.transient_reads:
            state.transient_reads -= 1
            return web.json_response({}, status=503)
        if request.path.endswith("/stat/sta"):
            if state.response_mode == "missing_data":
                return web.json_response({"meta": {"rc": "ok"}})
            if state.response_mode == "html":
                return web.Response(text="Login required")
            clients: list[dict[str, Any]] = [
                {
                    "mac": "00:11:22:33:44:55",
                    "name": "NAS",
                    "ip": "192.0.2.10",
                    "last_seen": int(time.time()),
                    "is_wired": True,
                    "sw_mac": "00:11:22:33:44:88",
                    "sw_port": 8,
                    "vlan": 10,
                },
                {
                    "mac": "00:11:22:33:44:66",
                    "name": "NAS",
                    "ip": "192.0.2.11",
                    "last_seen": int(time.time()),
                    "is_wired": True,
                    "vlan": 10,
                },
            ]
            if state.malformed:
                clients[1]["ipv6_addresses"] = [None]
            if state.response_mode == "missing_mac":
                clients[1].pop("mac")
            if state.response_mode == "duplicate_mac":
                clients[1]["mac"] = clients[0]["mac"]
            if state.uplinks:
                clients[1]["sw_mac"] = "00:11:22:33:44:aa"
                clients.append(
                    {
                        "mac": "00:11:22:33:44:bb",
                        "name": "Phone",
                        "ip": "192.0.2.13",
                        "last_seen": int(time.time()),
                        "is_wired": False,
                        "essid": "Home",
                        # Upper case: the lookup must not depend on the controller's MAC case.
                        "ap_mac": "00:11:22:33:44:77".upper(),
                    }
                )
            return web.json_response({"meta": {"rc": "ok"}, "data": clients})
        if request.path.endswith("/stat/device"):
            if state.device_status != 200:
                return web.json_response({}, status=state.device_status)
            switch = [
                {
                    "_id": "test-sw",
                    "mac": "00:11:22:33:44:88",
                    "name": "Core Switch",
                    "ip": "192.0.2.14",
                    "type": "usw",
                    "model": "USM8P",
                    "version": "1.0",
                    "state": 1,
                    "uplink": {},
                }
            ]
            return web.json_response(
                {
                    "meta": {"rc": "ok"},
                    "data": (switch if state.uplinks else [])
                    + [
                        {
                            "_id": "test-ap",
                            "mac": "00:11:22:33:44:77",
                            "name": "Office AP",
                            "ip": "192.0.2.12",
                            "type": "uap",
                            "model": "U6",
                            "version": "1.0",
                            "state": 1,
                            "uplink": {},
                        },
                        {
                            # A gateway reports its WAN address in ip and its LAN address in lan_ip.
                            "_id": "test-gw",
                            "mac": "00:11:22:33:44:99",
                            "name": "Gateway",
                            "ip": "198.51.100.7",
                            "lan_ip": "192.0.2.1",
                            "type": "udm",
                            "model": "UCGMAX",
                            "version": "1.0",
                            "state": 1,
                            "uplink": {},
                        },
                    ],
                }
            )
        if request.path.endswith("/rest/networkconf"):
            return web.json_response({"meta": {"rc": "ok"}, "data": [{"vlan": 10, "name": "Servers"}]})
        return web.json_response({}, status=404)

    loop = asyncio.new_event_loop()
    ready = threading.Event()

    async def start():
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handle)
        state.runner = web.AppRunner(app)
        await state.runner.setup()
        site = web.TCPSite(state.runner, "127.0.0.1", 0, ssl_context=context)
        state.site = site
        await site.start()
        state.url = f"https://127.0.0.1:{state.runner.addresses[0][1]}"
        ready.set()

    def serve():
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(start())
            loop.run_forever()
        finally:
            # cleanup and close run on this thread. loop.close() does not abort
            # the listening socket, and a timed-out cleanup must not skip that.
            try:
                if state.runner is not None and not loop.is_closed():
                    loop.run_until_complete(asyncio.wait_for(state.runner.cleanup(), timeout=5))
            except Exception:
                server = getattr(state.site, "_server", None)
                if server is not None:
                    server.close()
            finally:
                if not loop.is_closed():
                    loop.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        assert ready.wait(10), "HTTPS fixture failed to start"
        yield state
    finally:
        # Stop the loop even when the server thread is already closing it.
        if thread.is_alive():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                pass
            thread.join(timeout=10)
        if thread.is_alive():
            raise RuntimeError("UniFi fixture server did not stop")


@pytest.fixture
def inventory_cli(tmp_path, controller):
    config = tmp_path / "ansible.cfg"
    config.write_text("[inventory]\nany_unparsed_is_failed=true\n")
    source = tmp_path / "test.unifi.yml"
    env = {key: value for key, value in os.environ.items() if not key.startswith(("UNIFI_", "ANSIBLE_"))}
    collections = os.environ.get("UNIFI_TEST_COLLECTIONS_PATH", str(ROOT / "tests/_ansible_collections"))
    env.update(ANSIBLE_CONFIG=str(config), ANSIBLE_COLLECTIONS_PATH=collections)

    def run(environment=None, flags=(), **options):
        """Run ansible-inventory. An option set to None is left out of the inventory file."""
        settings = dict(
            plugin="aioue.network.unifi",
            url=controller.url,
            username="test-admin",
            password="test-password",
            validate_certs=False,
        )
        settings.update(options)
        source.write_text(yaml.safe_dump({key: value for key, value in settings.items() if value is not None}))
        result = subprocess.run(
            [sys.executable, "-m", "ansible.cli.inventory", "-i", str(source), "--list", *flags],
            cwd=tmp_path,
            env=env | (environment or {}),
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        hosts = {}
        # Verbose runs print their banner before the JSON document, which starts on a line of its own.
        start = re.search(r"^\{$", result.stdout, re.MULTILINE)
        document = result.stdout[start.start() :] if start else result.stdout
        # The tests read the JSON part as result.document.
        result.document = document  # ty: ignore[missing-attribute]
        if result.returncode == 0:
            data = json.loads(document)
            # Inventory JSON carries a serialization profile for unsafe strings.
            data = json.loads(document, cls=get_decoder(data["_meta"]["profile"]))
            hosts = data["_meta"]["hostvars"]
        return result, hosts

    return run


def test_password_inventory_collision_and_constructed_options(controller, inventory_cli):
    result, hosts = inventory_cli(
        include_devices=True,
        compose={"derived": "ip"},
        keyed_groups=[{"key": "vlan | string", "prefix": "kvlan"}],
        groups={"servers": "vlan == 10"},
    )
    assert result.returncode == 0, result.stderr
    assert set(hosts) == {"NAS__001122334455", "NAS__001122334466", "Office_AP", "Gateway"}
    assert hosts["Gateway"]["ansible_host"] == "192.0.2.1"
    assert "198.51.100.7" not in json.dumps(hosts)
    assert hosts["Office_AP"]["ansible_host"] == "192.0.2.12"
    assert hosts["NAS__001122334455"]["ansible_host"] == "192.0.2.10"
    assert hosts["NAS__001122334455"]["derived"] == "192.0.2.10"
    assert hosts["NAS__001122334455"]["sw_mac"] == "00:11:22:33:44:88"
    assert hosts["NAS__001122334455"]["switch_port"] == 8
    assert "port" not in hosts["NAS__001122334455"]
    assert "reserved name" not in result.stderr
    assert "UniFi hostname collision" in result.stderr
    groups = json.loads(result.stdout)
    assert set(groups["servers"]["hosts"]) == {"NAS__001122334455", "NAS__001122334466"}
    assert "NAS__001122334455" in groups["vlan_servers"]["hosts"]
    assert set(groups["kvlan_10"]["hosts"]) == {"NAS__001122334455", "NAS__001122334466"}
    assert controller.logins == 1
    assert all(
        path == "/" or path == "/api/auth/login" or path.startswith("/proxy/network/")
        for _method, path, _cookie in controller.requests
    )


def test_session_token_uses_cookie_without_password_login(controller, inventory_cli):
    result, hosts = inventory_cli(
        token=controller.token, username="{{ missing_variable }}", password="{{ missing_variable }}"
    )
    assert result.returncode == 0, result.stderr
    assert len(hosts) == 2
    assert controller.logins == 0
    assert any(path.endswith("/stat/sta") and token == controller.token for _method, path, token in controller.requests)


API_KEY = "fixture-Api-Key-0123456789"


def comparable(result, hosts):
    """The inventory without the per-request last-seen timestamps."""
    groups = {name: group for name, group in json.loads(result.document).items() if name != "_meta"}
    stable = {
        name: {key: value for key, value in host.items() if not key.startswith("last_seen")}
        for name, host in hosts.items()
    }
    return groups, stable


@pytest.mark.parametrize("source", ["file", "environment"])
def test_api_key_inventory_matches_password_inventory(controller, inventory_cli, source):
    options = dict(include_devices=True, keyed_groups=[{"key": "vlan | string", "prefix": "kvlan"}])
    password_result, password_hosts = inventory_cli(**options)
    assert password_result.returncode == 0, password_result.stderr
    expected = comparable(password_result, password_hosts)
    controller.logins = 0
    controller.requests.clear()
    controller.seen.clear()

    controller.api_key = API_KEY
    credentials = {"api_key": API_KEY} if source == "file" else {}
    result, hosts = inventory_cli(
        username=None,
        password=None,
        environment={"UNIFI_API_KEY": API_KEY} if source == "environment" else None,
        flags=("-vvv",),
        **credentials,
        **options,
    )
    assert result.returncode == 0, result.stderr
    assert comparable(result, hosts) == expected
    assert len(hosts) == 4
    # No login, no session cookie, and the key on every request, the root check included.
    assert controller.logins == 0
    assert controller.seen
    assert {request.path for request in controller.seen} >= {"/", "/proxy/network/api/s/default/stat/sta"}
    assert not any(request.path == "/api/auth/login" for request in controller.seen)
    assert all(request.api_key == API_KEY for request in controller.seen)
    assert all(request.cookie is None for request in controller.seen)
    assert all(token is None for _method, _path, token in controller.requests)
    assert API_KEY not in result.stdout + result.stderr


def test_wrong_api_key_is_a_clear_401_and_is_not_printed(controller, inventory_cli):
    controller.api_key = API_KEY
    wrong = "wrong-Api-Key-9876543210"
    result, _hosts = inventory_cli(username=None, password=None, api_key=wrong, flags=("-vvv",))
    assert result.returncode != 0
    assert "UniFi rejected the API key (401 Unauthorized): check api_key" in result.stderr
    assert "Authentication failed" not in result.stderr
    assert wrong not in result.stdout + result.stderr
    assert API_KEY not in result.stdout + result.stderr
    # The root request is the first to be refused, so nothing else is sent.
    assert [request.path for request in controller.seen] == ["/"]
    assert controller.logins == 0


def test_api_key_with_another_credential_fails_before_any_request(controller, inventory_cli):
    controller.api_key = API_KEY
    result, _hosts = inventory_cli(api_key=API_KEY, password="test-password", username=None)
    assert result.returncode != 0
    assert "api_key cannot be combined with password" in result.stderr
    assert API_KEY not in result.stdout + result.stderr
    result, _hosts = inventory_cli(
        username=None, password=None, api_key=API_KEY, environment={"UNIFI_USERNAME": "stray-admin"}
    )
    assert result.returncode != 0
    assert "api_key cannot be combined with username" in result.stderr
    assert "environment" in result.stderr
    assert "stray-admin" not in result.stdout + result.stderr
    assert controller.seen == []


def test_api_key_is_not_written_to_the_persistent_cache(controller, inventory_cli, tmp_path):
    controller.api_key = API_KEY
    options = dict(
        username=None,
        password=None,
        api_key=API_KEY,
        cache=True,
        cache_plugin="ansible.builtin.jsonfile",
        cache_connection=str(tmp_path / "cache"),
        cache_timeout=3600,
    )
    result, hosts = inventory_cli(**options)
    assert result.returncode == 0, result.stderr
    cached = list((tmp_path / "cache").iterdir())
    assert cached
    assert all(API_KEY not in entry.read_text() for entry in cached)
    request_count = len(controller.seen)
    result, again = inventory_cli(**options)
    assert result.returncode == 0, result.stderr
    assert again == hosts
    assert len(controller.seen) == request_count


def test_password_with_totp(controller, inventory_cli):
    controller.require_totp = True
    result, hosts = inventory_cli(totp_secret=controller.secret)
    assert result.returncode == 0, result.stderr
    assert len(hosts) == 2
    assert controller.logins == 2


def test_rejected_totp_does_not_ask_for_a_secret_that_is_set(controller, inventory_cli):
    controller.require_totp = True
    wrong = "KRSXG5CTMVRXEZLUKRSXG5CTMVRXEZLU"
    result, _hosts = inventory_cli(totp_secret=wrong)
    assert result.returncode != 0
    assert "UniFi rejected the 2FA code" in result.stderr
    assert "2FA is required" not in result.stderr
    assert wrong not in result.stderr
    # The login, then one attempt with the code: never more.
    assert controller.logins == 2
    result, _hosts = inventory_cli()
    assert result.returncode != 0
    assert "2FA is required; configure totp_secret" in result.stderr


def test_collision_fail_and_filters(controller, inventory_cli):
    result, _hosts = inventory_cli(hostname_collision="fail")
    assert result.returncode != 0
    assert "hostname collision" in result.stderr
    result, hosts = inventory_cli(filters=[{"exclude": "ip == '192.0.2.11'"}], hostname_collision="fail")
    assert result.returncode == 0, result.stderr
    assert set(hosts) == {"NAS"}


def test_malformed_record_policy(controller, inventory_cli):
    controller.malformed = True
    result, _hosts = inventory_cli()
    assert result.returncode != 0
    assert "Malformed UniFi record" in result.stderr
    result, hosts = inventory_cli(strict_records=False)
    assert result.returncode == 0, result.stderr
    assert set(hosts) == {"NAS"}
    assert "skipping" in result.stderr


@pytest.mark.parametrize(
    ("status", "expected"), [(401, "Authentication failed"), (403, "not authorized"), (429, "rate limit")]
)
def test_auth_failures_do_not_retry_login(controller, inventory_cli, status, expected):
    controller.status = status
    result, _hosts = inventory_cli(password="wrong" if status == 401 else "test-password")
    assert result.returncode != 0
    assert expected in result.stderr
    assert controller.logins == 1


SITE_PATH = "/proxy/network/api/self/sites"


def site_list_reads(controller):
    return [request for request in controller.seen if request.path == SITE_PATH]


@pytest.mark.parametrize("method", ["api_key", "password"])
def test_wrong_site_is_reported_as_a_missing_site_not_bad_credentials(controller, inventory_cli, method):
    options: dict[str, str | None] = {"site": "nosuchsite"}
    if method == "api_key":
        controller.api_key = API_KEY
        options |= {"username": None, "password": None, "api_key": API_KEY}
    result, _hosts = inventory_cli(flags=("-vvv",), **options)
    assert result.returncode != 0
    assert "UniFi site 'nosuchsite' was not found on this controller" in result.stderr
    assert "Sites this credential can read: default" in result.stderr
    assert "rejected the API key" not in result.stderr
    assert "Authentication failed" not in result.stderr
    # The NoSiteContext body is never echoed.
    assert "NoSiteContext" not in result.stdout + result.stderr
    assert len(site_list_reads(controller)) == 1
    assert controller.logins == (1 if method == "password" else 0)


def test_wrong_site_with_a_token_is_reported_as_a_missing_site(controller, inventory_cli):
    result, _hosts = inventory_cli(username=None, password=None, token=controller.token, site="nosuchsite")
    assert result.returncode != 0
    assert "UniFi site 'nosuchsite' was not found on this controller" in result.stderr
    assert controller.logins == 0


def test_wrong_site_lists_only_well_formed_names_and_caps_the_list(controller, inventory_cli):
    controller.api_key = API_KEY
    controller.sites = [f"site{number:02d}" for number in range(11)] + ["bad name<script>"]
    result, _hosts = inventory_cli(username=None, password=None, api_key=API_KEY, site="nosuchsite")
    assert result.returncode != 0
    assert "site00, site01, site02, site03, site04, site05, site06, site07, site08, site09 and 1 more" in result.stderr
    assert "bad name" not in result.stderr
    assert "<script>" not in result.stderr


def test_bad_api_key_with_a_wrong_site_keeps_the_credential_message(controller, inventory_cli):
    controller.api_key = API_KEY
    result, _hosts = inventory_cli(username=None, password=None, api_key="wrong-Api-Key-9876543210", site="nosuchsite")
    assert result.returncode != 0
    assert "UniFi rejected the API key (401 Unauthorized): check api_key" in result.stderr
    assert "was not found" not in result.stderr


def test_listed_site_that_still_gets_401_keeps_the_credential_message(controller, inventory_cli):
    # A 401 on a site the credential can list is not a site problem.
    controller.api_key = API_KEY
    controller.sites = ["default", "other"]
    controller.status = 401
    result, _hosts = inventory_cli(username=None, password=None, api_key=API_KEY)
    assert result.returncode != 0
    assert "UniFi rejected the API key (401 Unauthorized): check api_key" in result.stderr
    assert "was not found" not in result.stderr


@pytest.mark.parametrize(
    "body", [[], {"meta": {"rc": "ok"}}, {"data": {"name": "default"}}, {"data": ["default", None]}]
)
def test_malformed_site_list_keeps_the_credential_message(controller, inventory_cli, body):
    controller.api_key = API_KEY
    controller.sites_body = body
    result, _hosts = inventory_cli(username=None, password=None, api_key=API_KEY, site="nosuchsite")
    assert result.returncode != 0
    assert "UniFi rejected the API key (401 Unauthorized): check api_key" in result.stderr
    assert "Traceback" not in result.stderr


def test_successful_runs_do_not_read_the_site_list(controller, inventory_cli):
    password_result, _hosts = inventory_cli()
    assert password_result.returncode == 0, password_result.stderr
    controller.api_key = API_KEY
    key_result, _hosts = inventory_cli(username=None, password=None, api_key=API_KEY)
    assert key_result.returncode == 0, key_result.stderr
    assert not site_list_reads(controller)


def test_login_forbidden_names_credentials_not_site_permission(controller, inventory_cli):
    # UniFi OS answers a wrong password with 403 at login. Observed on a live controller.
    controller.login_status = 403
    result, _hosts = inventory_cli()
    assert result.returncode != 0
    assert "rejected the login" in result.stderr
    assert "not authorized to read" not in result.stderr
    assert controller.logins == 1


def test_read_retries_preserve_login(controller, inventory_cli):
    controller.transient_reads = 1
    result, hosts = inventory_cli()
    assert result.returncode == 0, result.stderr
    assert len(hosts) == 2
    assert controller.logins == 1
    assert sum(path.endswith("/stat/sta") for _method, path, _cookie in controller.requests) == 2


@pytest.mark.parametrize("credentials", ["password", "token", "api_key"])
def test_detection_is_retried_for_every_credential(controller, inventory_cli, credentials):
    # GET / is a plain read before any login, so a 503 there is retried like any other read.
    controller.transient_roots = 1
    controller.api_key = API_KEY if credentials == "api_key" else None
    options = {
        "password": {},
        "token": dict(token=controller.token, username=None, password=None),
        "api_key": dict(api_key=API_KEY, username=None, password=None),
    }[credentials]
    result, hosts = inventory_cli(**options)
    assert result.returncode == 0, result.stderr
    assert len(hosts) == 2
    assert sum(path == "/" for _method, path, _cookie in controller.requests) == 2
    assert controller.logins == (1 if credentials == "password" else 0)


def test_login_is_never_retried(controller, inventory_cli):
    # Repeated logins can lock out the account, so a 503 from the login itself is final.
    controller.login_status = 503
    result, _hosts = inventory_cli()
    assert result.returncode != 0
    assert controller.logins == 1


@pytest.mark.parametrize("option", ["username", "password"])
def test_templated_number_credential_is_refused_without_its_value(controller, inventory_cli, tmp_path, option):
    # YAML reads an unquoted 0123456 as the octal number 42798, which is not the password.
    (tmp_path / "secrets.yml").write_text("value: 0123456\n")
    lookup = "{{ (lookup('ansible.builtin.file', 'secrets.yml') | from_yaml).value }}"
    result, _hosts = inventory_cli(**{option: lookup})
    assert result.returncode != 0
    assert f"{option} must be a string" in result.stderr
    assert "42798" not in result.stderr and "0123456" not in result.stderr
    assert not controller.requests


def test_read_unauthorized_does_not_reauthenticate(controller, inventory_cli):
    controller.status = 401
    result, _hosts = inventory_cli()
    assert result.returncode != 0
    assert "Authentication failed" in result.stderr
    assert controller.logins == 1
    assert sum(path.endswith("/stat/sta") for _method, path, _cookie in controller.requests) == 1


# The guarantee under test is that the run fails and writes no inventory. A starting
# Network application answers 200 with a web page ("html").
@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("missing_data", "Invalid UniFi inventory response"),
        ("html", "the Network application is probably still starting"),
        ("duplicate_mac", "Conflicting UniFi records"),
    ],
)
def test_invalid_response_cannot_silently_empty_or_overwrite_inventory(controller, inventory_cli, mode, expected):
    controller.response_mode = mode
    result, _hosts = inventory_cli(strict_records=False)
    assert result.returncode != 0
    assert expected in result.stderr


def test_missing_mac_obeys_record_policy(controller, inventory_cli):
    controller.response_mode = "missing_mac"
    result, _hosts = inventory_cli()
    assert result.returncode != 0
    assert "missing or invalid MAC" in result.stderr
    result, hosts = inventory_cli(strict_records=False)
    assert result.returncode == 0, result.stderr
    assert set(hosts) == {"NAS"}
    assert "skipping" in result.stderr


UPLINK_KEY = (
    "[switch_name | default(ap_name) | default('')] | select | map('lower') | map('regex_replace', '[^a-z0-9_]', '_')"
)


def test_vlan_keyed_group_needs_a_string_key(controller, inventory_cli):
    # vlan is an integer, which ansible-core refuses as a group key.
    result, _hosts = inventory_cli(keyed_groups=[{"key": "vlan", "prefix": "vlan_id"}])
    assert result.returncode != 0
    result, _hosts = inventory_cli(keyed_groups=[{"key": "vlan | string", "prefix": "vlan_id"}])
    assert result.returncode == 0, result.stderr
    assert len(json.loads(result.document)["vlan_id_10"]["hosts"]) == 2


def test_documented_keyed_groups_are_strict_safe(controller, inventory_cli):
    # The phone has no vlan, and wired clients have no ap_name.
    controller.uplinks = True
    result, _hosts = inventory_cli(strict=True, keyed_groups=[{"key": "vlan | string", "prefix": "vlan_id"}])
    assert result.returncode != 0
    result, hosts = inventory_cli(
        strict=True,
        keyed_groups=[
            {"key": "[vlan | default('') | string] | select", "prefix": "vlan_id"},
            {"key": UPLINK_KEY, "prefix": "uplink"},
        ],
    )
    assert result.returncode == 0, result.stderr
    groups = json.loads(result.document)
    assert len(groups["vlan_id_10"]["hosts"]) == 2
    assert groups["uplink_office_ap"]["hosts"] == ["Phone"]


def test_validate_certs_env_canonical_name_wins_over_alias(controller, inventory_cli):
    # The fixture certificate is self-signed, so a run that validates must fail.
    both = {"UNIFI_VALIDATE_CERTS": "false", "UNIFI_VERIFY_SSL": "true"}
    result, hosts = inventory_cli(environment=both, validate_certs=None)
    assert result.returncode == 0, result.stderr
    assert len(hosts) == 2
    both = {"UNIFI_VALIDATE_CERTS": "true", "UNIFI_VERIFY_SSL": "false"}
    result, _hosts = inventory_cli(environment=both, validate_certs=None)
    assert result.returncode != 0
    assert "certificate not trusted" in result.stderr
    # The alias still works alone.
    result, hosts = inventory_cli(environment={"UNIFI_VERIFY_SSL": "false"}, validate_certs=None)
    assert result.returncode == 0, result.stderr


def test_invalid_session_and_tls_validation(controller, inventory_cli):
    result, _hosts = inventory_cli(token="invalid-session")
    assert result.returncode != 0
    assert "Session token expired or invalid" in result.stderr
    result, _hosts = inventory_cli(validate_certs=True)
    assert result.returncode != 0
    assert "TLS connection to the UniFi controller failed: certificate not trusted" in result.stderr
    assert controller.logins == 0


@pytest.mark.parametrize("credentials", ["password", "token", "api_key"])
def test_https_port_answering_404_names_the_url(controller, inventory_cli, credentials):
    # A port that serves HTTPS but not UniFi OS answers 404 to the detection request.
    controller.root_status = 404
    controller.api_key = API_KEY if credentials == "api_key" else None
    options = {
        "password": {},
        "token": dict(token=controller.token, username=None, password=None),
        "api_key": dict(api_key=API_KEY, username=None, password=None),
    }[credentials]
    result, _hosts = inventory_cli(**options)
    assert result.returncode != 0
    assert "UniFi controller answered 404 Not Found: check that url points at the UniFi OS console" in result.stderr
    assert "EndpointNotFound" not in result.stderr
    assert "requires a UniFi OS controller" not in result.stderr
    assert controller.logins == 0


@pytest.mark.parametrize("credentials", ["password", "token"])
def test_non_200_detection_without_404_still_says_not_unifi_os(controller, inventory_cli, credentials):
    controller.root_status = 204
    options = {} if credentials == "password" else dict(token=controller.token, username=None, password=None)
    result, _hosts = inventory_cli(**options)
    assert result.returncode != 0
    assert "This plugin requires a UniFi OS controller" in result.stderr
    # The password is not sent to a host that is not UniFi OS.
    assert all(method == "GET" for method, _path, _cookie in controller.requests)


def test_unreachable_controller_is_reported_as_a_connection_failure(inventory_cli):
    # Port 9 (discard) on loopback refuses connections quickly.
    result, _hosts = inventory_cli(url="https://127.0.0.1:9")
    assert result.returncode != 0
    assert "Cannot connect to the UniFi controller" in result.stderr


def test_https_url_on_plain_http_port_reports_a_handshake_failure(inventory_cli):
    # A real plain-HTTP listener, so the test follows whatever exception class the
    # installed aiohttp raises for this mistake. validate_certs is already false in
    # inventory_cli, so the validate_certs hint would be wrong advice here.
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result, _hosts = inventory_cli(url=f"https://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
        server.server_close()
    assert result.returncode != 0
    assert "TLS connection to the UniFi controller failed during the handshake" in result.stderr
    assert "validate_certs" not in result.stderr


def test_persistent_cache_reuses_then_refreshes(controller, inventory_cli, tmp_path):
    options = dict(
        cache=True,
        cache_plugin="ansible.builtin.jsonfile",
        cache_connection=str(tmp_path / "cache"),
        cache_timeout=3600,
    )
    result, hosts = inventory_cli(**options)
    assert result.returncode == 0, result.stderr
    request_count = len(controller.requests)
    result, cached = inventory_cli(**options)
    assert result.returncode == 0, result.stderr
    assert hosts == cached
    assert len(controller.requests) == request_count
    result, renamed = inventory_cli(**options, hostname="mac")
    assert result.returncode == 0, result.stderr
    assert set(renamed) == {"00-11-22-33-44-55", "00-11-22-33-44-66"}
    assert len(controller.requests) > request_count


# The README's keyed_groups example: one group per uplink device, wired or wireless.
UPLINK_KEYED_GROUP = {
    "key": (
        "[switch_name | default(ap_name) | default('')] | select"
        " | map('lower') | map('regex_replace', '[^a-z0-9_]', '_')"
    ),
    "prefix": "uplink",
}


def device_list_reads(controller):
    return sum(path.endswith("/stat/device") for _method, path, _cookie in controller.requests)


# strict: a client with no uplink name must make no uplink group and no error.
@pytest.mark.parametrize("strict", [False, True])
def test_uplink_names_come_from_the_device_list_without_adding_devices(controller, inventory_cli, strict):
    controller.uplinks = True
    result, hosts = inventory_cli(keyed_groups=[UPLINK_KEYED_GROUP], strict=strict)
    assert result.returncode == 0, result.stderr
    # include_devices is false: the device list names uplinks but adds no hosts.
    assert set(hosts) == {"NAS__001122334455", "NAS__001122334466", "Phone"}
    assert device_list_reads(controller) == 1
    assert hosts["NAS__001122334455"]["switch_name"] == "Core Switch"
    assert hosts["Phone"]["ap_name"] == "Office AP"
    assert hosts["Phone"]["ap_mac"] == "00:11:22:33:44:77".upper()
    # An sw_mac that is not in the device list leaves the name unset.
    assert hosts["NAS__001122334466"]["sw_mac"] == "00:11:22:33:44:aa"
    assert "switch_name" not in hosts["NAS__001122334466"]
    assert "ap_name" not in hosts["NAS__001122334455"]
    assert "switch_name" not in hosts["Phone"]
    groups = json.loads(result.document)
    assert groups["switch_core_switch"]["hosts"] == ["NAS__001122334455"]
    assert groups["ap_office_ap"]["hosts"] == ["Phone"]
    assert groups["uplink_core_switch"]["hosts"] == ["NAS__001122334455"]
    assert groups["uplink_office_ap"]["hosts"] == ["Phone"]
    assert {name for name in groups if name.startswith("uplink")} == {"uplink_core_switch", "uplink_office_ap"}
    assert not any(name in groups for name in ("unifi_devices", "unifi_usw", "unifi_uap"))


def test_uplink_names_reuse_the_device_fetch(controller, inventory_cli):
    controller.uplinks = True
    result, hosts = inventory_cli(include_devices=True)
    assert result.returncode == 0, result.stderr
    assert device_list_reads(controller) == 1
    assert hosts["NAS__001122334455"]["switch_name"] == "Core Switch"
    assert hosts["Phone"]["ap_name"] == "Office AP"
    assert {"Core_Switch", "Office_AP", "Gateway"} <= set(hosts)


def test_resolve_uplink_names_false_skips_the_device_list(controller, inventory_cli):
    controller.uplinks = True
    result, hosts = inventory_cli(resolve_uplink_names=False)
    assert result.returncode == 0, result.stderr
    assert device_list_reads(controller) == 0
    assert not any("switch_name" in host or "ap_name" in host for host in hosts.values())
    groups = json.loads(result.document)
    assert not any(name.startswith(("switch_", "ap_")) for name in groups)


def test_failed_device_list_leaves_uplink_names_unset(controller, inventory_cli):
    controller.uplinks = True
    controller.device_status = 500
    result, hosts = inventory_cli()
    assert result.returncode == 0, result.stderr
    assert "Unable to fetch UniFi device names" in result.stderr
    assert "resolve_uplink_names: false" in result.stderr
    assert set(hosts) == {"NAS__001122334455", "NAS__001122334466", "Phone"}
    assert not any("switch_name" in host or "ap_name" in host for host in hosts.values())
