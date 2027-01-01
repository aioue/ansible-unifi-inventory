[![CI](https://github.com/aioue/ansible-unifi-inventory/actions/workflows/ci.yml/badge.svg)](https://github.com/aioue/ansible-unifi-inventory/actions/workflows/ci.yml)
[![Galaxy](https://img.shields.io/ansible/collection/v/aioue/network)](https://galaxy.ansible.com/ui/repo/published/aioue/network/)
[![Release](https://img.shields.io/github/v/release/aioue/ansible-unifi-inventory)](https://github.com/aioue/ansible-unifi-inventory/releases)

# aioue.network

An Ansible inventory plugin that discovers clients and optional infrastructure devices from a UniFi controller using [aiounifi](https://github.com/Kane610/aiounifi). It reads controller data; Ansible connection credentials and playbooks remain your responsibility.

## Quick start

Install the collection and its Python dependencies in the same environment that runs Ansible. Galaxy installs collection dependencies, but does not install Python libraries.

```bash
python3 -m venv .venv   # Python 3.13 or newer
source .venv/bin/activate
python -m pip install 'ansible-core>=2.21.5' 'aiounifi>=105' 'aiohttp>=3.14.5' PyYAML pyotp
ansible-galaxy collection install aioue.network
```

Python 3.13 or newer is required. The current baseline is Ansible Core 2.21.5, aiounifi 105, and aiohttp 3.14.5. See [requirements.txt](requirements.txt) and [meta/runtime.yml](meta/runtime.yml). Older Ansible Core releases, including 2.20, are not tested and not supported.

CI tests these declared minimums on Python 3.13 and, daily, the newest releases of aiounifi and Ansible Core on Python 3.14 and 3.15. A newer aiounifi can still break the plugin before a fix is released.

Create `prod.unifi.yml`:

```yaml
plugin: aioue.network.unifi
url: https://unifi.example.net
site: default
validate_certs: true
include_devices: false
last_seen_minutes: 30
```

Supply a local controller account through the environment:

```bash
export UNIFI_USERNAME=ansible-inventory
read -r -s -p 'UniFi password: ' UNIFI_PASSWORD
export UNIFI_PASSWORD
ansible-inventory -i prod.unifi.yml --graph
ansible-inventory -i prod.unifi.yml --host nas-server
```

The password prompt above uses Bash. Use your shell's equivalent or a secret manager. Add private inventory files and `.env` files to your own project's `.gitignore`.

Inventory files named `*.unifi.yml` or `*.unifi.yaml` are recognised automatically; `inventory/unifi.yaml` also works. The `plugin` value must be `aioue.network.unifi`.

## Authentication and TLS

There are three ways to authenticate. All three read the same classic Network endpoints, so they give the same hosts, groups and host variables (see [Groups and host variables](#groups-and-host-variables)); only the credential differs.

- **API key** (`api_key` / `UNIFI_API_KEY`): a UniFi Network API key, sent as the `X-API-KEY` header on every request. There is no login, session cookie or 2FA, so no login rate limit applies, and the key can be revoked in the console. Use this for unattended runs.
- **Password** (`username` and `password`, or `UNIFI_USERNAME` and `UNIFI_PASSWORD`): a local account with access to the Network application, with `totp_secret` / `UNIFI_TOTP_SECRET` (the Base32 shared secret from authenticator setup) when the account requires TOTP.
- **Session cookie** (`token` / `UNIFI_TOKEN`): an existing UniFi OS `TOKEN` cookie. It takes precedence over password credentials. Session cookies expire; this mode skips login and cannot renew the session. Keep them secret.

`api_key` cannot be combined with `token`, `username`, `password` or `totp_secret`: the plugin stops with an error that names the options in conflict, never their values. Environment variables count, so a `UNIFI_USERNAME` left over from another setup is a conflict.

The API key must be a UniFi Network API key made on the console that `url` points at. It is not a unifi.ui.com cloud (Site Manager) key, and it is not the `TOKEN` cookie; do not pass a key as `token`. Tested on a UCG Max with UniFi Network 11.1.61. Not tested: older Network versions, keys limited to read-only access, and unifi.ui.com cloud keys (not expected to work).

Create a key in the console under Settings → Control Plane → Integrations → Create New API Key, and copy it when it is shown. The web UI does this through the console's own API, which you can also call with a logged-in session: `POST /proxy/users/api/v2/user/<user id>/keys` with `{"name": "ansible", "expired_at": <epoch seconds>}`. The answer holds the key as `full_api_key`. `DELETE /proxy/users/api/v2/keys/<id>` removes it.

```bash
export UNIFI_API_KEY=...   # no username, password, token or totp_secret anywhere
ansible-inventory -i prod.unifi.yml --graph
```

Connection credentials support Jinja2 lookups, including encrypted files:

```yaml
username: "{{ (lookup('ansible.builtin.unvault', 'secrets.yml') | from_yaml).unifi_username }}"
password: "{{ (lookup('ansible.builtin.unvault', 'secrets.yml') | from_yaml).unifi_password }}"
```

Encrypt `secrets.yml` with Ansible Vault and pass `--ask-vault-pass` or your configured vault password source when loading inventory.

Certificate verification is enabled by default. Trust your controller's CA using the system trust store or `SSL_CERT_FILE`. Use `validate_certs: false` only when you accept an unverified TLS connection. `verify_ssl` remains an alias.

## Options

Inventory YAML values take precedence over environment values. Keep credentials out of YAML when you want environment injection. [inventory/.env.example](inventory/.env.example) lists supported environment names; the plugin does not load `.env` files automatically.

| YAML option | Environment | Default / purpose |
|-------------|-------------|-------------------|
| `url` | `UNIFI_URL` | Required controller base URL |
| `api_key` | `UNIFI_API_KEY` | UniFi Network API key; cannot be combined with the credentials below |
| `username` | `UNIFI_USERNAME` | Password login account |
| `password` | `UNIFI_PASSWORD` | Password login secret |
| `totp_secret` | `UNIFI_TOTP_SECRET` | Optional TOTP seed |
| `token` | `UNIFI_TOKEN` | Existing UniFi OS `TOKEN` session cookie |
| `site` | `UNIFI_SITE` | `default` |
| `validate_certs` | `UNIFI_VALIDATE_CERTS`, `UNIFI_VERIFY_SSL` | `true`; `verify_ssl` is an alias. If both variables are set, `UNIFI_VALIDATE_CERTS` wins |
| `api_timeout` | - | `30` seconds for each request attempt. A transient failure (timeout, dropped connection, 502, 503) is retried up to 3 attempts in all, with 1 s and 2 s back-off, so an unreachable controller with the default takes a little over 90 s to fail |
| `include_devices` | `UNIFI_INCLUDE_DEVICES` | `false` |
| `resolve_uplink_names` | - | `true`; name each client's switch or access point (`switch_name`, `ap_name`) |
| `exclude_clients` | `UNIFI_EXCLUDE_CLIENTS` | `false`; skips client fetching |
| `exclude_devices` | `UNIFI_EXCLUDE_DEVICES` | `false`; overrides `include_devices` |
| `last_seen_minutes` | `UNIFI_LAST_SEEN_MINUTES` | `30`; the plugin reads only currently connected clients, and this filters them by last-seen time. It never adds offline clients, so raising it does not bring back clients that have disconnected. Must be greater than zero |
| `hostname` | `UNIFI_HOSTNAME` | `name` or `mac` |
| `hostname_collision` | `UNIFI_HOSTNAME_COLLISION` | `disambiguate` or `fail` |
| `strict_records` | - | `true`; fail on malformed controller records |
| `allow_historical_addresses` | - | `true`; allow last-known / reserved client IPs |

Run `ansible-doc -t inventory aioue.network.unifi` for the full option reference.

With `hostname: name` a client is named from the first of its UniFi name, its DHCP hostname, then its `display_name`, `alias` and `friendly_name` that is a non-blank string. A blank name such as `"   "` is skipped, so the DHCP hostname behind it is still used. Surrounding whitespace is trimmed, and characters outside letters, digits, underscores, dots, and hyphens become underscores. `unifi_name` holds whichever of those names was used, for example the DHCP hostname when the client has no UniFi name, unsanitized. A name that sanitizes to nothing becomes the hyphenated MAC, such as `aa-bb-cc-dd-ee-ff`. Only when none of them is a non-blank string does a client use the manufacturer (OUI) and the last three MAC bytes when the controller sent an OUI, and otherwise the MAC with colons turned into underscores; `unifi_name` is then omitted. A device uses its UniFi name, and otherwise its model and the last three MAC bytes. `hostname: mac` uses the hyphenated MAC and stays stable when friendly names change.

Duplicate hostnames are renamed with a MAC suffix. `localhost`, `127.0.0.1`, and `::1` are renamed the same way, because Ansible would otherwise treat that client as the implicit localhost. One warning names each shared hostname and how many hosts were renamed. This also applies to names that collide after sanitisation, such as `Living Room` and `Living_Room`. Unique names stay unchanged. Set `hostname_collision: fail` to stop inventory loading instead. Only names already in the inventory when this source is parsed are checked against, so list the UniFi source after static sources (`-i static.yml -i prod.unifi.yml`). If the UniFi source comes first, a later source with the same host name merges into the UniFi host silently and can override `ansible_host`.

Malformed client/device records fail inventory loading by default. Set `strict_records: false` to skip them with warnings. This option is independent of Ansible's `strict` setting for composed expressions.

IPv4 is preferred, then a current usable IPv6 address, including an IPv6 address in the `ip` field. A zone id is removed. Unscoped link-local IPv6 cannot be used as a connection address and is omitted from `ipv6_addresses`. Historical `last_ip` and `fixed_ip` are used only when the controller reported neither a usable IPv4 nor a usable IPv6 address. Set `allow_historical_addresses: false` to require a current address.

## Groups and host variables

Clients join `unifi_clients` and either `unifi_wired_clients` or `unifi_wireless_clients`. Available network metadata adds `ssid_<name>`, `network_<name>`, `vlan_<id>`, and `vlan_<name>` groups. A wired client also joins `switch_<name>`, named after the device in its `sw_mac`, usually the switch it is plugged into, and a wireless client joins `ap_<name>`, named after its access point. Group names use lowercase letters, digits, and underscores. Distinct names that sanitize to one group, such as `Home WiFi` and `home_wifi`, share that group and produce one warning.

With `include_devices: true`, infrastructure joins `unifi_devices` and its type group, such as `unifi_uap` or `unifi_usw`. State and capabilities can add `device_state_connected`, `unifi_upgradable`, `unifi_overheating`, or `unifi_poe_powered`.

Typical client variables:

```json
{
  "ansible_host": "192.168.30.13",
  "mac": "aa:bb:cc:dd:ee:ff",
  "unifi_name": "Kitchen Echo",
  "ipv4": "192.168.30.13",
  "is_wired": false,
  "site": "default",
  "ssid": "home.iot",
  "ap_mac": "aa:bb:cc:00:00:02",
  "ap_name": "Office AP",
  "network": "IoT",
  "vlan": 30,
  "vlan_name": "IoT",
  "last_seen_unix": 1784745212,
  "last_seen_iso": "2026-07-22T18:33:32Z"
}
```

Clients can also expose IPv6 addresses, upstream AP/switch MACs, `switch_port`, reservation address, guest/blocked status, lifecycle timestamps, and manufacturer information. Devices expose model, type, firmware, adoption/state, uptime, available firmware updates, uplink, PoE port, temperature, outlet, and system-stat information when reported. A gateway's `ansible_host` is its LAN address, not the WAN address UniFi reports in `ip`. Optional variables are omitted when unavailable. Inspect a host with `ansible-inventory --host HOST` before using optional fields in expressions.

`switch_name` (wired clients) and `ap_name` (wireless clients) are the UniFi names of the devices whose MACs are in `sw_mac` and `ap_mac`. They come from the device list, so when devices are not fetched (`include_devices` off or `exclude_devices` on) each run makes one extra request for it; the devices still do not become hosts. A name is left unset when no named device has that MAC, and both are left unset, with a warning, when the device list cannot be read. Set `resolve_uplink_names: false` to skip the lookup and the extra request.

## Filtering and composed groups

Standard Ansible `compose`, `groups`, and `keyed_groups` options are supported, along with include/exclude `filters`:

```yaml
plugin: aioue.network.unifi
url: https://unifi.example.net
include_devices: true

# A matching include keeps a host; the first matching rule wins.
# Hosts with no matching rule are included.
filters:
  - exclude: ssid | default('') == 'Guest'

compose:
  ansible_user: "'automation'"

keyed_groups:
  - key: network
    prefix: network
    separator: "_"
  # One group per uplink device, wired or wireless: uplink_office_ap.
  # A client with no uplink name gives an empty list, which makes no group,
  # also with strict: true (an empty string would fail the run under strict).
  - key: "[switch_name | default(ap_name) | default('')] | select | map('lower') | map('regex_replace', '[^a-z0-9_]', '_')"
    prefix: uplink
```

The plugin already builds `ssid_`, `network_`, `vlan_`, `switch_` and `ap_` groups, so do not rebuild them with `keyed_groups`; an `ssid` keyed group duplicates `ssid_<name>` and fails under `strict: true` for wired clients, which have no `ssid`. A keyed group key must be a string or a list of strings, and `vlan` is an integer, which ansible-core rejects ("Invalid group name format ... got _AnsibleTaggedInt"). Convert it with `key: vlan | string`. A client with no `vlan` then fails under `strict: true`; use `key: "[vlan | default('') | string] | select"` to give it no group instead.

Use `strict: true` to fail when a composed expression cannot be evaluated. This is Ansible's constructed-inventory option.

## Caching

Use Ansible inventory caching to reduce controller requests:

```yaml
cache: true
cache_plugin: ansible.builtin.jsonfile
cache_connection: .cache/unifi_inventory
cache_timeout: 30
```

The cache contains host addresses and network metadata. Keep it private: the cache file is written with the cache plugin's default permissions (for `jsonfile`, the process umask, typically `0644`), so put `cache_connection` in a private directory. A cached result is served without contacting the controller, so a revoked or changed credential keeps working until `cache_timeout` expires. Configuration changes affecting fetched inventory invalidate existing entries; expired entries refresh automatically. To inspect current controller data, temporarily use `cache: false`.

The former `cache_ttl` / `cache_path` options and `UNIFI_CACHE_TTL` / `UNIFI_CACHE_PATH` variables were removed in 1.1.0. Use the standard Ansible options above.

## Usage

```bash
ansible-inventory -i prod.unifi.yml --list
ansible-inventory -i prod.unifi.yml --graph unifi_wired_clients
ansible-playbook -i prod.unifi.yml site.yml --limit unifi_clients
ansible-playbook -i static_hosts.yml -i prod.unifi.yml site.yml
```

Use separate inventory sources for different controllers or sites. Ensure connection credentials are available for each source.

## Troubleshooting

- Authentication failures: check the account, permissions, credential mode, and TOTP seed. Inventory caching reduces repeated password logins and controller rate limits.
- "UniFi rejected the login (403 Forbidden)": the username or password is wrong, or the account is locked out or not allowed to sign in to this controller.
- "UniFi login rate limit reached": UniFi throttles logins. Wait before retrying, and use inventory caching or an API key, which makes no login.
- "UniFi controller answered 404 Not Found: check that url points at the UniFi OS console ...": `url` reaches a service that is not the UniFi OS console, for example an HTTPS port that answers 404. Use `https://<host>`, normally on port 443, not another service or port.
- "UniFi rejected the API key (401 Unauthorized)": the key is wrong, expired or revoked, or it is not a Network API key from this console.
- "UniFi site '...' was not found on this controller, or the account or API key cannot access it": `site` is wrong, or the credential cannot read that site. This applies to every auth method. The message lists the site names the credential can read; `site` takes the short name (for example `default`), not the display name.
- "UniFi rejected the 2FA code": `totp_secret` is set, but the code made from it was refused. Use the Base32 shared secret for this account, not a 6-digit code, and check the clock on the machine that runs Ansible.
- "UniFi answered with something other than JSON": the Network application is probably still starting, for example after an update. Try again in a few minutes. If it keeps happening, check `url`.
- "UniFi API key is not authorized to read this site's inventory (403 Forbidden)": the account that created the key cannot read that site.
- "password must be a string, but its template gave another type" (or another connection option): the value is a number in the file it comes from. Put quotes around it there; without them YAML reads `0123` as 83.
- "api_key cannot be combined with ...": remove the other credentials, including `UNIFI_USERNAME`, `UNIFI_PASSWORD`, `UNIFI_TOKEN` and `UNIFI_TOTP_SECRET` in the environment.
- Certificate failures: trust the controller CA and use a URL matching its certificate. The error reads "TLS connection to the UniFi controller failed: certificate not trusted".
- "TLS connection to the UniFi controller failed during the handshake": the port does not serve HTTPS, for example an `https://` URL on a plain-HTTP port. Check `url`; `validate_certs: false` does not help here.
- Empty inventory: check `site`, `last_seen_minutes` (only connected clients are read, so a client that has disconnected is never listed), exclusion switches, and filters. Devices require `include_devices: true`.
- Stale data: reduce `cache_timeout` or set `cache: false` for a fresh read.
- Timeouts: check controller reachability and `api_timeout`. It applies to each request attempt and transient failures are retried, so a failing run can take about three times `api_timeout`.
- `Unable to parse ... as an inventory source` warning and an empty inventory: by default Ansible treats a source that fails to parse as a warning. Set `any_unparsed_is_failed = True` under `[inventory]` in `ansible.cfg` (or `ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED=True`) so a failure stops the run. With several inventory sources, this also fails the run when only one source is down.
- aiounifi "not compatible" error: the installed aiounifi changed an API this collection uses. Install a release the collection was tested with, upgrade the collection, or [report it](CONTRIBUTING.md#reporting-bugs).

Include version information and sanitised errors when [reporting a bug](CONTRIBUTING.md#reporting-bugs). Follow [SECURITY.md](SECURITY.md) for vulnerabilities.

## Upgrading

```bash
ansible-galaxy collection install aioue.network --upgrade
python -m pip install --upgrade aiounifi aiohttp PyYAML pyotp
```

If upgrading a copied standalone plugin, install the collection, change the inventory directive to `plugin: aioue.network.unifi`, and remove custom discovery settings for the old plugin. Review [CHANGELOG.md](CHANGELOG.md) for release-specific changes.

## Agent skill

[skills/ansible-unifi-inventory/SKILL.md](skills/ansible-unifi-inventory/SKILL.md) teaches coding agents (Claude Code, Codex and others that read `SKILL.md`) to configure, run and debug this plugin. It is not part of the Galaxy collection.

## Development and license

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and checks, and [MAINTAINERS.md](MAINTAINERS.md) for releases.

[GPL-3.0-or-later](LICENSE). Copyright (c) 2025 Tom Paine.
