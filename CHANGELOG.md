# Changelog

## 1.7.1 (2027-01-01)

The inventory works the same as in 1.7.0.

**Maintenance:**

- Remove an unused logger and a duplicate timeout check from the plugin.
- Check the plugin for unused code with Vulture, and for likely bugs with Ruff's `B` rules, on every pull request.

## 1.7.0 (2027-01-01)

**Upgrade note:**

- Require aiounifi 105 or newer, up from 97. Upgrade it with `python -m pip install --upgrade aiounifi`. Since release 98, aiounifi no longer writes the password in its debug log.

**Inventory:**

- Say that UniFi rejected the 2FA code when `totp_secret` is set but wrong. With aiounifi 98 and newer, the error asked you to configure `totp_secret` even though it was already set.
- Say that the Network application is probably still starting when UniFi answers with a web page instead of data. The error used to be only "UniFi API request failed (ApplicationNotReady)".

**Maintenance:**

- Update the emulated devices in the live tests to unifi-emu 0.8.0, from its new home at oddparts/unifi-emu.

## 1.6.2 (2027-01-01)

**Inventory:**

- Retry the first request to the controller when you use a username and password. A dropped connection or a 502 or 503 there used to stop the run at once; an API key or a token already had the retry. The login itself is still sent only once, so it cannot lock the account.
- Check that the controller runs UniFi OS before sending the username and password.
- Stop with a clear error when a template gives a number for `username`, `password` or another connection option. YAML reads an unquoted `0123` as 83, so the controller rejected the login and the error blamed the password. Put quotes around the value.

**Maintenance:**

- Keep local inventory files with credentials out of a collection you build yourself. Published releases are built from a clean checkout and never had them.
- Install the filtering collection for CI from GitHub, so a Galaxy outage no longer fails every check.
- Pin Ruff in one place, `.pre-commit-config.yaml`, and run it through pre-commit in CI.
- Set time limits on the CI, CodeQL and release jobs.
- Let each test suite run on its own in a fresh checkout.

## 1.6.1 (2026-12-19)

**Documentation:**

- Rewrite the notes for 1.5.0 to 1.6.0 in shorter, plainer sentences. The plugin is the same as in 1.6.0.

## 1.6.0 (2026-12-19)

**Inventory:**

- Support Python 3.13. Earlier releases needed Python 3.14.

**Documentation:**

- State that only Ansible Core 2.21.5 and newer is supported. Ansible Core 2.20 is not tested.

**Maintenance:**

None of these change how the plugin behaves.

- Test on Python 3.13, 3.14 and 3.15, and test the oldest supported version of every dependency.
- Publish only tags that are on `main`.
- Create the GitHub release before the upload to Galaxy, so a failed release can be run again.
- Run the same checks in the release workflow as in CI, and stop using a third-party action to create the release.
- Pin the lint tools to exact versions, and let Dependabot keep the pre-commit hook up to date.
- Stop storing the GitHub token in workflow checkouts.
- Remove Python 2 compatibility code from the plugin.

## 1.5.2 (2026-12-12)

**Inventory:**

- Name a client from its DHCP hostname (or `display_name`, `alias` or `friendly_name`) when its UniFi name is blank or only spaces. Before, such a client was named from its manufacturer and MAC address.
- Give a clear error when the controller answers 404 Not Found. This usually means `url` points at the wrong port or service, and the message now says so.
- Use `UNIFI_VALIDATE_CERTS` when both it and `UNIFI_VERIFY_SSL` are set.

**Documentation:**

- Explain that `last_seen_minutes` only filters clients the controller lists as connected. Raising it does not bring back clients that have left.
- Correct the order used to name hosts: UniFi name, DHCP hostname, `display_name`, `alias`, `friendly_name`, then the manufacturer and the last three bytes of the MAC address. `unifi_name` holds the name that was used.
- Explain that name collisions are checked only against hosts already in the inventory, so the UniFi source should come after static sources.
- Fix the `keyed_groups` examples. Use `key: vlan | string`, because `vlan` is a number. Drop the `ssid` example: it repeats the built-in `ssid_` groups and fails with `strict: true`.
- Explain that `api_timeout` applies to each attempt and that a failed request is tried up to three times. With the defaults, an unreachable controller takes about 90 seconds to fail.
- Add Troubleshooting entries for a rejected login (403), the login rate limit and the 404 error.
- Advise keeping `cache_connection` in a private directory, because the cache file gets the cache plugin's default permissions. A cached result is used without asking the controller until `cache_timeout` expires.
- Fix the example inventory file, which said API keys were not supported.

## 1.5.1 (2026-12-12)

**Inventory:**

- Report a `site` that does not exist as a wrong site, not as bad credentials. UniFi answers a read of an unknown site with 401, which looked like a failed login. After a 401 the plugin now reads the site list once. If `site` is not in it, the error says so and lists the sites the credentials can read. A successful run makes no extra request.

## 1.5.0 (2026-12-12)

**Inventory:**

- Log in with a UniFi Network API key (`api_key` or `UNIFI_API_KEY`). The key is sent in the `X-API-KEY` header, so there is no login, session cookie or 2FA, and the key can be revoked in the console. The hosts, groups and host variables are the same as with a password login. `api_key` cannot be combined with `token`, `username`, `password` or `totp_secret`. Tested on a UCG Max with UniFi Network 11.1.61.
- Suggest `api_key` when a `token` is rejected.
- Add the name of the switch or access point each client is connected to. Wired clients get `switch_name` and join `switch_<name>`. Wireless clients get `ap_name` and join `ap_<name>`. When devices are not fetched, this needs one extra request per run; set `resolve_uplink_names: false` to skip it. A host whose name matches one of the new groups gets a MAC suffix, as with other group names.

**Maintenance:**

- Pin the shared bot-merge workflow to a commit instead of `main`.
- Add a live test suite that runs the plugin against a real UniFi OS Server. It runs weekly and before each release.

## 1.4.3 (2026-12-10)

**Inventory:**

- Give the `validate_certs` hint only for an untrusted certificate. Other TLS failures, such as an `https://` URL on a port that speaks plain HTTP, now say the handshake failed and to check the URL and port.
- Report "Cannot connect" only when the connection cannot be opened. A connection the controller drops during a read is no longer reported as a URL or port problem.

## 1.4.2 (2026-12-10)

**Inventory:**

- Use a gateway's LAN address (`lan_ip`) as its `ansible_host` and `ip`. UniFi sends the gateway's WAN address in `ip`, so a gateway used to appear under its public IP.
- Report a rejected login as a credentials problem. UniFi OS answers a wrong username or password with HTTP 403, which was reported as "account is not authorized to read this site's inventory".
- Name TLS certificate failures and unreachable controllers. Both used to read "UniFi API request failed (RequestError)". The messages still leave out the underlying exception text.
- Report an HTTP 429 on a read as throttling instead of a generic request failure.

## 1.4.1 (2026-12-10)

**Inventory:**

- Report an aiounifi that is installed but cannot be imported as an incompatible release. The error names the installed aiounifi and aiohttp versions and the original import error. It used to say to install aiounifi, which hid an API change in a new aiounifi release.

**Maintenance:**

- Restore the dependency floors that Dependabot had raised: aiounifi 97, PyYAML 6.0.3, pyotp 2.10.0 and Ansible Core 2.21.5. CI's minimum run now tests what the README and `meta/runtime.yml` promise. Dependabot no longer proposes version updates for these packages, so raise them by hand in a release.
- Run CI daily on main so a new aiounifi or Ansible Core release that breaks the plugin shows up within a day.
- Leave major Dependabot updates for review. Minor and patch updates still merge once checks pass.
- Document `any_unparsed_is_failed` so a source that fails to parse stops the run.

## 1.4.0 (2026-10-22)

**Inventory:**

- Keep the infrastructure device when the same MAC is both a client and a device. Wireless-uplinked access points appear in both lists.
- Prefer a current address, including IPv6 in the `ip` field, over `last_ip` and `fixed_ip`. Drop zone ids and addresses that cannot be used off the controller.
- Omit optional host variables the controller did not send, including `unifi_name` when no name was sent. aiounifi substitutes `0` and `false` for many missing keys.
- Treat a missing `is_wired` or `last_seen` as a malformed client. A missing `is_wired` used to look wireless.
- Disambiguate `localhost`, `127.0.0.1`, and `::1`. Fall back to the MAC when a friendly name sanitizes to nothing.
- Refuse redirects on login and API calls. UniFi OS detection can still read the root redirect it already asked not to follow.
- Map an SSO MFA login with no `totp_secret` to the 2FA error. Report wrapped timeouts, `NoPermission`, and login rate limits separately, without chaining response bodies into the error.
- Warn once when different names sanitize to one group, and once per shared hostname.

**Maintenance:**

- Require aiohttp 3.14.5+ and `community.library_inventory_filtering_v1` 1.1.5+. Python 3.14+, Ansible Core 2.21.5+, and aiounifi 97+ stay the floor.
- Pin CodeQL Action v4.39.1. Auto-merge Dependabot minor and patch updates, including grouped CodeQL action bumps, after required checks. Major bumps and integer aiounifi releases stay for review. A pip update whose notes say "breaking change" stays for review.
- Keep a bare `pytest` on the same paths CI runs.

**Upgrade notes:**

- A client with a current IPv6 address and a historical IPv4 address now uses the IPv6 address. `allow_historical_addresses: false` still requires a current address.
- A client record with no `is_wired` fails `strict_records` instead of joining `unifi_wireless_clients`. Set `strict_records: false` to skip it.
- `last_seen_minutes: 0` is rejected. Use a positive number of minutes.
- Hosts named `localhost`, `127.0.0.1`, or `::1` gain a MAC suffix. `unifi_name` is absent when the controller sent no name.
- Cache entries refresh once because `validate_certs` is part of the cache fingerprint.
- Optional host variables that were `0` or `false` only because the field was missing are now omitted.

## 1.3.0 (2026-10-08)

**Inventory:**

- Disambiguate duplicate hostnames with MAC suffixes and warnings. Set `hostname_collision: fail` to reject collisions instead.
- Check collisions across clients, devices, sanitised names, and other inventory sources before adding hosts.
- Invalidate cached records when controller, site, selection, or address settings change.
- Validate controller settings, response envelopes, identities, addresses, and timestamps. Malformed records fail by default; `strict_records: false` skips them with warnings.
- Retry transient reads up to three times without repeating failed logins. Report authentication, permission, timeout, and rate-limit failures separately.
- Restore AP and switch metadata with aiounifi 97 and handle missing optional device fields.
- Support UniFi OS `TOKEN` session cookies with IP-based controllers and the correct Network endpoint.

**Maintenance:**

- Require Python 3.14+, Ansible Core 2.21.5+, aiounifi 97+, and aiohttp 3.14.4+.
- Test minimum and latest dependencies, real Ansible inventory loading against an HTTPS fixture, and the installed collection archive.
- Keep sanity test trees outside the checkout without deleting caller-owned files. Exclude development files from release archives.
- Validate release notes before publication and publish the tested archive with a SHA-256 checksum.
- Update pinned Actions, Dependabot, and Python/Actions CodeQL checks. Restrict automatic merging to individual Dependabot patch updates.
- Shorten the README, correct authentication examples, and add private vulnerability reporting instructions.

**Upgrade notes:**

- Friendly names are sanitised; colliding names receive suffixes. Review inventory names before running playbooks. `hostname: mac` avoids changes when friendly names change.
- `token` accepts an expiring UniFi OS login cookie, not a Network Integrations API key. Password login, with optional TOTP, remains the unattended authentication method.
- Historical client addresses remain enabled by default. Set `allow_historical_addresses: false` to require a current address. The `address_source` host variable identifies `ip`, `last_ip`, `fixed_ip`, or `ipv6`.
- Existing cache entries refresh once to adopt the new cache format.
- The physical switch-port variable is now `switch_port`; the former `port` variable used an Ansible-reserved name. Update expressions referring to it.

## 1.2.2 (2026-08-25)

**Fixes:**

- Use UniFi `last_ip` then `fixed_ip` when a client has no `ip` field, so DHCP-reserved wired hosts still get `ansible_host`

## 1.2.1 (2026-08-10)

**Maintenance:**

- Enable Dependabot for GitHub Actions and pip dependencies
- Auto-merge eligible Dependabot and CodeQL security fix pull requests after CI
- Restrict CI workflow `GITHUB_TOKEN` permissions (CodeQL compliance)
- Publish GitHub Release notes from matching `CHANGELOG.md` sections
- Validate `galaxy.yml` version matches the release tag in the release workflow

**Documentation:**

- Add CodeQL and Dependabot status badges to README

## 1.2.0 (2026-07-31)

**Improvements:**

- Add `validate_certs` inventory option (`verify_ssl` remains supported as an alias)
- Add `api_timeout`, `exclude_clients`, and `exclude_devices` inventory options
- `exclude_clients` / `exclude_devices` skip the corresponding UniFi API fetches
- Run `ansible-test sanity` and Ruff on every pull request
- Add `CONTRIBUTING.md`, `MAINTAINERS.md`, pre-commit hooks, and Ruff configuration

**Fixes:**

- Pass explicit aiohttp `ssl=False` when certificate validation is disabled so `REQUESTS_CA_BUNDLE` / `SSL_CERT_FILE` in the environment cannot force verification anyway
- Use `ssl.create_default_context()` for aiounifi when validation is enabled (instead of bare `True`)

## 1.1.6 (2026-07-22)

**Fixes:**

- Serialize aiounifi v92 `StrEnum` values (e.g. `DeviceType`) before Ansible inventory storage
- Map aiounifi `AuthenticationRateLimitError` when available (v91+)

**Dependencies:**

- Require aiounifi v91+ and `pyotp` (SSO 2FA and rate-limit support; tested with v92)

**Documentation:**

- Refresh README inventory examples from a live run with aiounifi v92

## 1.1.5 (2026-07-22)

**Improvements (closes parts of #4):**

- Client host variables: `fixed_ip`, `unifi_hostname`, `device_name`, lifecycle timestamps, `switch_depth`, `wired_rate_mbps`, `powersave_enabled`
- Device host variables: thermal fields, `last_seen`, LED state, `outlets` summary
- Trim `uplink` to a compact summary (drops rx/tx counters)
- Device groups: `device_state_*`, `unifi_upgradable`, `unifi_overheating`, `unifi_poe_powered`

**Tests:**

- Cover optional hostvar helpers, handler iteration, stale client filtering, thermal/outlet device fields, and status groups

## 1.1.4 (2026-07-22)

**Fixes:**

- Install `community.library_inventory_filtering_v1` into the test collections path in CI/release workflows

## 1.1.3 (2026-07-22)

**Improvements:**

- Expose additional device host variables from aiounifi: `device_id`, `upgradable`, `overheating`, `uptime`, `uplink`, `client_count`, system stats, and `poe_ports` (per-port PoE state on switches)
- Expose client `is_guest`, `blocked`, and `firmware_version` when reported by UniFi
- Add optional `totp_secret` inventory option (forward-compatible with [aiounifi PR #990](https://github.com/Kane610/aiounifi/pull/990) automated 2FA login)

**Fixes:**

- Install filtering collection into the test collections path so unit tests do not depend on `~/.ansible/collections`

**Tests:**

- Refresh README inventory examples from a live run (graph, PoE ports, device stats)

## 1.1.2 (2026-07-22)

**Fixes:**

- Serialize UniFi device enums (e.g. `DeviceState`) for Ansible inventory host variables when `include_devices: true`
- Sanitize all host variables before compose/keyed_groups processing
- Surface clearer errors when UniFi login rate limits are hit (429 / `AUTHENTICATION_FAILED_LIMIT_REACHED`)

**Documentation:**

- Refresh README inventory examples from a live run (clients, VLAN/SSID groups, and UniFi devices)

## 1.1.1 (2026-07-22)

**Fixes:**

- Inline `filters` plugin documentation so Galaxy import no longer fails on the external doc fragment
- Upgrade GitHub Actions to Node 24 runtimes (`checkout@v5`, `setup-python@v6`, `action-gh-release@v3`)
- Set `ANSIBLE_COLLECTIONS_PATH` during release prep to silence ansible-galaxy install warnings

## 1.1.0 (2026-07-22)

**Breaking changes:**

- Removed `cache_ttl` and `cache_path` plugin options; use standard Ansible inventory caching (`cache`, `cache_plugin`, `cache_timeout` in `ansible.cfg` or inventory source config)

**Improvements:**

- Added standard Ansible inventory caching via the `inventory_cache` documentation fragment
- Added `hostname` option (`name` or `mac`); friendly names remain the default, with `mac` for stable keys
- Added Constructable inventory support: `keyed_groups`, `compose`, `groups`, and `filters` (via `community.library_inventory_filtering_v1`)
- Inventory files named `*.unifi.yml` or `*.unifi.yaml` are auto-detected by the plugin
- Declared dependency on `community.library_inventory_filtering_v1` (`>=1.0.0`)
- Added `meta/execution-environment.yml` for Ansible Execution Environment builds
- Pinned `aiounifi>=82.0.0` in `requirements.txt`
- Async controller fetch runs in a dedicated thread to avoid event-loop conflicts
- Avoids private `aiounifi` handler APIs where possible
- Connection options (`url`, `username`, `password`, `token`) support Jinja2 templating for vault lookups and variables in inventory files
- Added light unit tests and CI workflow (pytest)

## 1.0.0 (2026-03-22)

**Breaking changes:**

- Converted to Ansible collection `aioue.network` - install via `ansible-galaxy collection install`
- Plugin FQCN is now `aioue.network.unifi` (was `unifi`)
- Inventory files must use `plugin: aioue.network.unifi`
- Minimum Python version raised to 3.12 (was 3.11)

**Improvements:**

- Collection structure (`galaxy.yml`, `meta/runtime.yml`) for standard installation
- `verify_file()` now uses YAML parsing instead of fragile string matching
- `aiounifi` dependency changed from exact pin to `>=77` floor
- Improved README with collection install instructions, migration guide, and auth docs
- `ansible.cfg` moved to `ansible.cfg.example` (not needed when installed as a collection)

**Contributors:**

- Lenny Shirley ([@lennysh](https://github.com/lennysh)) - initial collection conversion
