# Changelog

## 1.6.0 (2026-12-19)

**Inventory:**

- Support Python 3.13. Python 3.14 was required only because three `except` clauses were written without parentheses, which Python 3.13 cannot parse. The floor is now Python 3.13, the same as aiounifi's.

**Documentation:**

- State that Ansible Core releases older than 2.21.5, including 2.20, are not tested and not supported.

**Maintenance:**

- Test three combinations in CI instead of two: the declared minimums on Python 3.13, and the newest releases on Python 3.14 and 3.15. Python 3.15 was not tested before.
- Install the declared floor of `community.library_inventory_filtering_v1` in CI's minimum run. Both runs used to install the newest release, so the floor in `galaxy.yml` was never tested.
- Refuse to release a tag whose commit is not on `main`.
- Create the GitHub release before publishing to Galaxy, with `gh` instead of a third-party action. If the Galaxy step fails, the job can be re-run; in the old order a failed GitHub step left a Galaxy version that every re-run refused as already published.
- Run the ty type check in the release workflow, as CI does.
- Pin ruff exactly, as ty already is, so every CI run lints with the same version. Bring the pre-commit hook to that version and let Dependabot keep it there.
- Stop leaving the workflow token in the checkout's git configuration (`persist-credentials: false`).
- Remove Python 2 compatibility lines from the plugin and use built-in generic types (`dict`, `list`, `tuple`) in its type hints.

## 1.5.2 (2026-12-12)

**Inventory:**

- Name a client from its DHCP hostname when its UniFi name is blank. A name of only spaces was taken as a name and then discarded, so the host fell back to the manufacturer and MAC even when a `hostname`, `display_name`, `alias` or `friendly_name` was present. The first of those that is a non-blank string is now used.
- Report a controller that answers 404 Not Found with a clear message. For example, `url` on an HTTPS port that is not the UniFi OS console ended with "UniFi API request failed (EndpointNotFound)". The error now reads "UniFi controller answered 404 Not Found: check that url points at the UniFi OS console (normally https://<host> on port 443), not another service or port".
- Make `UNIFI_VALIDATE_CERTS` win over its alias `UNIFI_VERIFY_SSL` when both are set. Ansible gives the last-listed variable precedence and the alias was listed last.

**Documentation:**

- Explain that `last_seen_minutes` filters only the clients the controller lists as currently connected, so raising it does not bring back clients that have disconnected.
- Correct how hosts are named: the UniFi name, then the DHCP hostname, then `display_name`, `alias` and `friendly_name`, and only then the manufacturer and the last three MAC bytes (not four). `unifi_name` holds whichever name was used.
- State that only names already in the inventory when the UniFi source is parsed are checked for collisions, so list the UniFi source after static sources.
- Show `key: vlan | string` for a `keyed_groups` entry on `vlan`, which is an integer, and drop the `ssid` keyed group from the examples because it repeats the plugin's `ssid_` groups and fails under `strict: true` for wired clients.
- Say that `api_timeout` applies to each request attempt and that transient failures are retried up to three attempts, so an unreachable controller with the default takes a little over 90 seconds.
- Add Troubleshooting entries for the 403 login rejection, the login rate limit and the 404 message.
- Note that the cache file is written with the cache plugin's default permissions, so `cache_connection` belongs in a private directory, and that a cached result is served without contacting the controller until `cache_timeout` expires.
- Correct the example inventory file, which said API keys were unsupported.

## 1.5.1 (2026-12-12)

**Inventory:**

- Report a `site` that does not exist as a missing site instead of bad credentials. UniFi answers a read of an unknown site with HTTP 401, which was reported as a rejected API key, expired token or failed login. When a read gets 401, the plugin now reads the site list once, and if `site` is not in it the error names `site` and lists the site names the credential can read. If that read fails or the site is listed, the original credential message is unchanged. A successful run makes no extra request.

## 1.5.0 (2026-12-12)

**Inventory:**

- Authenticate with a UniFi Network API key (`api_key` or `UNIFI_API_KEY`). The key is sent as the `X-API-KEY` header, so there is no login, session cookie or 2FA, and the key can be revoked in the console. The same hosts, groups and host variables are returned as with a password login. A rejected key is reported as "UniFi rejected the API key (401 Unauthorized)", and a key without access to the site as a 403 that names the key. `api_key` cannot be combined with `token`, `username`, `password` or `totp_secret`, including values from the environment; the error names the options, not their values. Tested on a UCG Max with UniFi Network 11.1.61, and by the live suite on UniFi OS Server 6.0.24 with Network 10.6.109.
- Point a rejected `token` at the new `api_key` option in its error message.
- Name the switch or access point each client is connected to. Wired clients get `switch_name` and join `switch_<name>`; wireless clients get `ap_name` and join `ap_<name>`. The name is the UniFi name of the device in `sw_mac` or `ap_mac`, and is left unset when no named device has that MAC. When devices are not fetched (`include_devices` off or `exclude_devices` on), this reads the device list once more per run, which adds no hosts; if that read fails, the run continues with a warning. Set `resolve_uplink_names: false` to skip it. A host already named `switch_<something>` or `ap_<something>` that matches a new group is renamed with a MAC suffix, as for other group names.

**Maintenance:**

- Pin the shared `bot-pr-merge` workflow to a commit instead of `main`, which CodeQL flagged (`actions/unpinned-tag`).
- Add a live test suite (`tests/live/`) that runs the plugin against a real UniFi OS Server and Network application, with emulated devices and clients. `tests/live/stack/stack.sh up` starts it in a Lima VM. A weekly CI job, also run before each release, installs the newest UniFi OS Server and records its version and the Network application's in the job summary.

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
