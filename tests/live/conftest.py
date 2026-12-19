"""Fixtures for the live suite: a real UniFi OS Server started by stack/stack.sh.

The suite runs against the console named in tests/live/stack/.env, which
`stack.sh up` writes. UNIFI_LIVE_URL, UNIFI_LIVE_USERNAME and UNIFI_LIVE_PASSWORD
in the environment override it. With neither, or with a console that does not
answer, every test is skipped.

UniFi OS offers two-factor login only to UI.com (SSO) accounts, which a local
throwaway console cannot create, so the TOTP test runs only when
UNIFI_LIVE_TOTP_USERNAME, UNIFI_LIVE_TOTP_PASSWORD and UNIFI_LIVE_TOTP_SECRET
name such an account on the console under test.

The console rate-limits logins, so the suite logs in as few times as it can: one
login here for the versions, a session token and a session to create an API key
with, then one inventory run per authentication method.
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import ansible._internal
import pytest
import yaml
from ansible.module_utils.common.json import get_decoder

ansible._internal.setup()  # marks this process as a controller so inventory_legacy decodes

STACK = Path(__file__).resolve().parent / "stack"
ROOT = STACK.parents[2]
sys.path.insert(0, str(STACK))

from client import Console  # noqa: E402

# The unit suite's conftest links this checkout in as the aioue.network
# collection (or selects an installed build). The live job runs only this
# directory, so it loads that setup itself rather than copying it.
_collection_setup = importlib.util.spec_from_file_location("unit_conftest", ROOT / "tests/unit/conftest.py")
assert _collection_setup is not None and _collection_setup.loader is not None
_collection_setup.loader.exec_module(importlib.util.module_from_spec(_collection_setup))

KEYS = (
    "UNIFI_LIVE_URL",
    "UNIFI_LIVE_USERNAME",
    "UNIFI_LIVE_PASSWORD",
    "UNIFI_LIVE_TOTP_USERNAME",
    "UNIFI_LIVE_TOTP_PASSWORD",
    "UNIFI_LIVE_TOTP_SECRET",
    "UNIFI_LIVE_UOS_INSTALLED",
)


def _settings() -> dict[str, str]:
    settings = {}
    env_file = STACK / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            key, separator, value = line.partition("=")
            if separator and key in KEYS:
                settings[key] = value
    settings.update({key: os.environ[key] for key in KEYS if os.environ.get(key)})
    return settings


def _probe(settings: dict[str, str]) -> dict[str, Any]:
    """Log in once, and read the versions and a session token."""
    console = Console(settings["UNIFI_LIVE_URL"])
    status, body = console.login(settings["UNIFI_LIVE_USERNAME"], settings["UNIFI_LIVE_PASSWORD"])
    if status != 200:
        raise RuntimeError(f"the console refused the suite's login with {status}: {str(body)[:200]}")
    _status, sysinfo = console.call("GET", "/proxy/network/api/s/default/stat/sysinfo")
    return {
        # The logged-in session, so a test that needs the console's own API does not log in again.
        "console": console,
        "token": console.cookie("TOKEN"),
        # The console does not report its own version; stack.sh records the one it installed.
        "uos": settings.get("UNIFI_LIVE_UOS_INSTALLED", "unknown"),
        "network": str(sysinfo["data"][0].get("version", "unknown"))
        if isinstance(sysinfo, dict) and sysinfo.get("data")
        else "unknown",
    }


def pytest_configure(config):
    settings = _settings()
    live: dict[str, Any] = {"settings": settings, "skip": None, "probe": {}}
    config.unifi_live = live
    if not {"UNIFI_LIVE_URL", "UNIFI_LIVE_USERNAME", "UNIFI_LIVE_PASSWORD"} <= settings.keys():
        config.unifi_live["skip"] = "no live stack: run tests/live/stack/stack.sh up"
        return
    if config.getoption("collectonly"):
        # Listing the tests needs no console, and a login counts against its rate limit.
        return
    try:
        config.unifi_live["probe"] = _probe(settings)
    except (OSError, http.client.HTTPException, RuntimeError) as error:
        config.unifi_live["skip"] = f"live stack not usable: {error}"
    # CI sets this, so a stack that failed to start fails the job instead of
    # passing it with every test skipped.
    if config.unifi_live["skip"] and os.environ.get("UNIFI_LIVE_REQUIRED") == "1":
        raise pytest.UsageError(config.unifi_live["skip"])


def pytest_report_header(config):
    live = config.unifi_live
    if live["skip"]:
        return [live["skip"]]
    probe = live["probe"]
    if not probe:  # --collect-only
        return []
    line = f"UniFi OS Server {probe['uos']}, UniFi Network application {probe['network']}"
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as file:
            file.write(f"Live suite against {line}\n\n")
    return [f"live stack: {live['settings']['UNIFI_LIVE_URL']}", line]


def pytest_collection_modifyitems(config, items):
    reason = config.unifi_live["skip"]
    if reason:
        # The hook sees every collected item, so `pytest tests` must not skip the unit suite too.
        live_dir = Path(__file__).parent
        for item in items:
            if live_dir in item.path.parents:
                item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(scope="session")
def live(pytestconfig):
    return pytestconfig.unifi_live


@pytest.fixture(scope="session")
def inventory(live, tmp_path_factory):
    """Run ansible-inventory against the live console with the given options.

    Returns the completed process, the inventory's groups, and its hostvars.
    """
    tmp_path = tmp_path_factory.mktemp("live")
    config = tmp_path / "ansible.cfg"
    config.write_text("[inventory]\nany_unparsed_is_failed=true\n")
    env = {key: value for key, value in os.environ.items() if not key.startswith(("UNIFI_", "ANSIBLE_"))}
    collections = os.environ.get("UNIFI_TEST_COLLECTIONS_PATH", str(ROOT / "tests/_ansible_collections"))
    env.update(ANSIBLE_CONFIG=str(config), ANSIBLE_COLLECTIONS_PATH=collections)

    def run(**options):
        settings = {
            "plugin": "aioue.network.unifi",
            "url": live["settings"]["UNIFI_LIVE_URL"],
            "validate_certs": False,
        }
        settings.update(options)
        source = tmp_path / "live.unifi.yml"
        source.write_text(yaml.safe_dump(settings))
        result = subprocess.run(
            [sys.executable, "-m", "ansible.cli.inventory", "-i", str(source), "--list"],
            cwd=tmp_path,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            return result, {}, {}
        data = json.loads(result.stdout)
        hostvars = json.loads(result.stdout, cls=get_decoder(data["_meta"]["profile"]))["_meta"]["hostvars"]
        return result, data, hostvars

    return run
