---
name: ansible-unifi-inventory
description: Configure, run and debug the aioue.network.unifi Ansible dynamic inventory plugin, which turns clients and devices on a UniFi (Ubiquiti UDM, UCG, Cloud Key) controller into Ansible hosts and groups. Use when writing or reviewing a *.unifi.yml inventory, choosing UniFi credentials (API key, password, TOTP, TOKEN cookie), targeting playbooks at UniFi-discovered hosts, or fixing an empty inventory, a wrong ansible_host, renamed hosts, or login, TLS, 429 or aiounifi errors.
---

# aioue.network.unifi inventory

The plugin logs in to a UniFi OS controller with aiounifi, reads clients (and devices when asked), and returns them as Ansible hosts with groups and host variables. It only reads the controller; it never changes it. Connection details for the discovered hosts (SSH users, keys, WinRM) are the user's job.

Sources of truth, newest first: `ansible-doc -t inventory aioue.network.unifi` for the installed version, then `README.md` and `CHANGELOG.md` at https://github.com/aioue/ansible-unifi-inventory. Check the installed version with `ansible-galaxy collection list aioue.network` before relying on behaviour from a recent release.

## Rules

- **Never put secrets in inventory YAML as plain text.** Use `UNIFI_API_KEY`, or `UNIFI_USERNAME` / `UNIFI_PASSWORD` (and `UNIFI_TOTP_SECRET`), in the environment, or a Jinja2 `unvault` lookup into an Ansible Vault file. Never print, log or commit API keys, credentials, `TOKEN` cookies or TOTP seeds.
- **Know which credential wins.** YAML values win over environment values, so leave a credential out of the YAML when the environment should supply it. A non-empty `token` (including a stray `UNIFI_TOKEN`) disables password login whatever its source; unset it when using a password. `api_key` is different: it is mutually exclusive with `token`, `username`, `password` and `totp_secret`, and any of them set, in YAML or in the environment, is an error that names the options. Unset the stray variable rather than adding the key beside it.
- **Do not target `all`.** The inventory holds every recently seen client: phones, TVs, speakers, cameras. Run plays against named groups or `--limit` lists of managed hosts, and check the host list with `ansible-inventory --graph` before a live run.
- **Keep certificate checks on.** `validate_certs` defaults to `true`. For a self-signed or private-CA controller, trust the CA (`SSL_CERT_FILE` or the system store) and use a URL that matches the certificate. Set `validate_certs: false` only when the user accepts an unverified connection, and say so when you do.
- **Turn on caching** for anything run more than once (`cache: true`, `cache_timeout`). A cached result is served without contacting the controller, so a revoked credential keeps working until `cache_timeout` expires. Every uncached password run logs in again, and UniFi OS rate-limits logins with HTTP 429. An API key makes no login, so that limit does not apply, but caching still saves requests.
- **Use `api_key` for unattended runs.** Create a UniFi Network API key on the console (Settings → Control Plane → Integrations) and pass it as `api_key` / `UNIFI_API_KEY`. It is revocable and needs no login, rate limit or 2FA. It must come from the console in `url`, not from unifi.ui.com. Never pass an API key as `token`: `token` takes the UniFi OS `TOKEN` login cookie, which expires and cannot be renewed by the plugin. Password login (plus `totp_secret` for 2FA accounts) remains the alternative. Requires collection 1.5.0 or later; older releases reject keys.
- **Never edit the installed collection** under `ansible_collections/aioue/network/`. Configure behaviour in the inventory file; report plugin bugs upstream.

## Setup

Install the Python libraries listed in the collection's `requirements.txt` into the same Python that runs `ansible-core`; Galaxy does not install them. Python and Ansible Core minimums are in `meta/runtime.yml` and the plugin's `requirements` (`ansible-doc`). For example:

```bash
python -m pip install ansible-core aiounifi aiohttp PyYAML pyotp
ansible-galaxy collection install aioue.network
```

The inventory file must be named `*.unifi.yml`, `*.unifi.yaml` or exactly `unifi.yml` / `unifi.yaml`, or be any `.yml` / `.yaml` file whose `plugin:` is `aioue.network.unifi`.

Minimal, safe inventory (`prod.unifi.yml`):

```yaml
plugin: aioue.network.unifi
url: https://192.168.1.1          # https only, no path; a port is allowed. UNIFI_URL also works
site: default                     # site short ID, not its display name
validate_certs: true
include_devices: false            # true adds APs, switches and gateways
last_seen_minutes: 30             # filters currently connected clients by last-seen time, never adds offline ones; must be > 0
cache: true
cache_plugin: ansible.builtin.jsonfile
cache_connection: .cache/unifi_inventory   # relative to where Ansible runs; holds addresses, keep it in a private directory (files get the default umask, often 0644) and gitignored
cache_timeout: 300
```

Credentials from Ansible Vault instead of the environment:

```yaml
username: "{{ (lookup('ansible.builtin.unvault', 'secrets.yml') | from_yaml).unifi_username }}"
password: "{{ (lookup('ansible.builtin.unvault', 'secrets.yml') | from_yaml).unifi_password }}"
```

Load it with `--vault-password-file` or `ANSIBLE_VAULT_PASSWORD_FILE`. Do not use `--ask-vault-pass` in an unattended or agent run; it waits for input.

With an API key, the inventory file needs no credential at all when `UNIFI_API_KEY` is exported:

```yaml
plugin: aioue.network.unifi
url: https://192.168.1.1
```

For password login, use a dedicated local controller account with read access to the Network application. ui.com SSO and 2FA accounts need `totp_secret`: the Base32 setup seed, not a 6-digit code.

Add `any_unparsed_is_failed = True` under `[inventory]` in `ansible.cfg` (or `ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED=True` for one run). Without it a failed UniFi source is only a warning, the inventory is empty, and plays report `skipping: no hosts matched`, which looks like success. The tradeoff: with several sources, one source that is down fails the whole run.

## Verify before use

```bash
ansible-inventory -i prod.unifi.yml --graph                     # groups and hostnames
ansible-inventory -i prod.unifi.yml --host <hostname>           # one host's variables
ansible-inventory -i prod.unifi.yml --list --output inv.json     # write to a file, then parse the file
```

Add `-vvv` to see why a source failed. Add `--flush-cache` (works with `ansible-inventory` and `ansible-playbook`) to read current controller data without editing the file.

## Hosts, groups and variables

- **Hostnames** come from the first non-blank of the UniFi name, the DHCP hostname, then `display_name`, `alias` and `friendly_name`, sanitised: whitespace trimmed, anything outside letters, digits, `_`, `.` and `-` becomes `_`. `unifi_name` holds whichever name was used, unsanitised (so the DHCP hostname for a client with no UniFi name). Only when none is a non-blank string does a client use the manufacturer (OUI) plus the last three MAC bytes, else the MAC, and `unifi_name` is unset. Names that collide (after sanitising, with `localhost`, or with a group name) get a MAC suffix and a warning. Renaming a device in the UniFi UI renames the host on the next run. Use `hostname: mac` for names that survive renames, or `hostname_collision: fail` to stop on a collision instead of renaming.
- **Groups:** `unifi_clients`, `unifi_wired_clients`, `unifi_wireless_clients`, plus `ssid_<name>`, `network_<name>`, `vlan_<id>`, `vlan_<name>` when the controller reports them, and (since 1.5.0) `switch_<name>` for a wired client's switch and `ap_<name>` for a wireless client's access point. With `include_devices: true`: `unifi_devices`, `unifi_<type>` from the device's `type` field (e.g. `unifi_uap`, `unifi_usw`, `unifi_udm`; `unifi_unknown` if missing), and state groups such as `device_state_connected`, `unifi_upgradable`, `unifi_overheating`, `unifi_poe_powered`. Group names are lowercased with other characters turned into `_`. `last_seen_minutes` does not filter devices: use `device_state_connected` to target live infrastructure. For clients it only filters the currently connected clients the plugin reads, so raising it never brings back a client that has disconnected.
- **`ansible_host` for clients:** IPv4 first, then a current usable IPv6, then (only if `allow_historical_addresses: true`, the default) the last known `last_ip` or reserved `fixed_ip`. `address_source` (clients only) says which: `ip`, `last_ip`, `fixed_ip` or `ipv6`. An offline client with a stale address is the usual cause of SSH timeouts to the wrong IP; set `allow_historical_addresses: false` when a current address is required. Clients and devices with no usable address are dropped without a warning.
- **`ansible_host` for devices:** the device's `ip`. Since 1.4.2 a gateway uses its LAN address (`lan_ip`); on older releases a gateway shows its WAN IP.
- **Uplink names** (since 1.5.0): `switch_name` and `ap_name` are the UniFi names of the devices in `sw_mac` and `ap_mac`, so group or filter by them instead of mapping MACs yourself. They need the device list: when devices are not fetched (`include_devices` off or `exclude_devices` on) that is one extra request per run, and the devices still do not become hosts. Unset when no named device has that MAC or the device list failed (with a warning). `resolve_uplink_names: false` turns the lookup off.
- **Optional variables** (IPv6 list, `switch_port`, `ap_mac`, `sw_mac`, `switch_name`, `ap_name`, `fixed_ip`, `vlan`, `network`, `is_guest`, device firmware, uplink, PoE, temperature and more) are omitted when the controller did not send them, and devices never get client variables. Guard every one with `default(...)` or `is defined` in `compose`, `groups`, `keyed_groups`, `filters` and templates, and inspect a real host first. The switch port variable is `switch_port`, not `port` (renamed in 1.3.0).

## Shaping the inventory

Prefer the plugin's own options over post-processing. The plugin already builds the `ssid_`, `network_`, `vlan_`, `switch_`, `ap_` and `unifi_<type>` groups; do not rebuild them with `keyed_groups` (that adds case-preserving duplicates such as `network_IoT` next to `network_iot`, and an `ssid` key fails under `strict: true` for wired clients). A keyed group key must be a string or a list of strings: `vlan` is an integer and is rejected ("Invalid group name format ... got _AnsibleTaggedInt"), so write `key: vlan | string`, or `key: "[vlan | default('') | string] | select"` to be strict-safe for clients with no `vlan`.

```yaml
exclude_clients: false     # true skips the client fetch (devices only)
exclude_devices: false     # true wins over include_devices
filters:                   # first matching rule decides; no match means included
  - exclude: is_guest | default(false)
  - exclude: ssid | default('') == 'Guest'
  - include: vlan | default(0) == 30   # keep VLAN 30 ...
  - exclude: true                      # ... and drop everything else
compose:
  ansible_user: "'automation'"
groups:
  linux_servers: unifi_name | default('') is match('srv-')
keyed_groups:
  - key: oui | default('')   # an empty value makes no group and no error
    prefix: vendor
strict: true                 # fail when a compose, groups or keyed_groups expression errors
```

An `include` rule only keeps hosts that a later rule would drop; on its own it filters nothing. End with `exclude: true` to make the list an allow-list.

With `strict: true`, any expression that touches a missing variable fails the whole source, so every key needs a `default(...)`. `strict` (Ansible's constructed option) and `strict_records` (this plugin: fail on malformed controller records, default `true`) are separate switches. Leave `strict_records` on unless a specific record is known to be bad; `false` drops hosts with only a warning.

Combine sources by passing several `-i` flags, or a directory. List static and other sources before the UniFi file (`-i static.yml -i prod.unifi.yml`): collisions are only checked against hosts already in the inventory when the UniFi source is parsed. If the UniFi source comes first, a later source with the same host name merges into the UniFi host silently and can override `ansible_host`. Other sources (a static file, a hypervisor inventory) can give better addresses for VMs. One file covers one controller and one site; use a file per site.

## Troubleshooting

Match the error text, then fix the cause, not the symptom. Older releases word some of these differently; check `CHANGELOG.md` for the installed version.

| Message or symptom | Cause and fix |
|--------------------|---------------|
| `Unable to parse ... as an inventory source`, empty inventory | The source failed and Ansible only warned. Re-run `ansible-inventory --graph -vvv` for the real error; set `any_unparsed_is_failed` |
| `Authentication required: provide api_key, token or username+password` | The environment variables are not exported to this process, or a vault lookup returned an empty value |
| `api_key cannot be combined with ...` | A credential other than the key is set. The message names the options; environment variables count, so look for a stray `UNIFI_USERNAME`, `UNIFI_PASSWORD`, `UNIFI_TOKEN` or `UNIFI_TOTP_SECRET` |
| `UniFi rejected the API key (401 Unauthorized) ...` | The key is wrong, expired or revoked, or it is a unifi.ui.com key or a `TOKEN` cookie. Make a new Network API key on this console |
| `UniFi site '...' was not found on this controller, or the account or API key cannot access it ...` | `site` is wrong, or the credential cannot read that site. Any auth method. The message lists the readable site names; use one as `site` |
| `UniFi API key is not authorized to read this site's inventory (403 Forbidden) ...` | The account that created the key cannot read that site |
| `url must be an HTTPS controller origin ...` | Use `https://host[:port]` with no path, no trailing `/network`, no `http://` and no credentials |
| `site must contain only letters ...` | `site` is the short site ID (e.g. `default`), not the display name |
| `UniFi controller answered 404 Not Found: check that url points at the UniFi OS console ...` | `url` reaches a service that is not the UniFi OS console, such as an HTTPS port that answers 404. Use `https://<host>`, normally port 443 |
| `UniFi rejected the login (403 Forbidden) ...` | Wrong username or password, account locked out, or not allowed to sign in. Check which credential source won (see Rules) |
| `Authentication failed: check username, password, and totp_secret` | The login or a read got HTTP 401. Check the credentials and the TOTP seed. A wrong `site` reads as the site-not-found message instead (older releases show this for a wrong `site` too) |
| `2FA is required; configure totp_secret ...` | The account has 2FA or is an SSO account. Supply the Base32 seed as `totp_secret` |
| `UniFi rejected the 2FA code` | `totp_secret` is set but wrong for this account, or the clock on the Ansible machine is off. Do not retry in a loop: each run logs in |
| `UniFi answered with something other than JSON` | The Network application is probably still starting (after a reboot or update). Wait a few minutes; if it persists, check `url` |
| `Session token expired or invalid ...` | The `TOKEN` cookie expired, or an API key was passed as `token`. Use `api_key` for a key, or password login |
| `UniFi account is not authorized to read this site's inventory` | The account lacks Network access for that site. On 1.4.1 and older a wrong password also shows this |
| `TLS connection to the UniFi controller failed: certificate not trusted ...` | Untrusted or mismatched certificate. Trust the CA with `SSL_CERT_FILE`, or use a URL the certificate names |
| `TLS connection to the UniFi controller failed during the handshake ...` | The port does not serve HTTPS, for example an `https://` URL on a plain-HTTP port. Fix `url`; `validate_certs: false` does not help (1.4.3+) |
| `Cannot connect to the UniFi controller ...` / `... timed out ...` | Wrong host or port, no route (VPN, VLAN, firewall), or a slow controller. Raise `api_timeout` only after reachability is confirmed. It applies per request attempt and transient failures are retried up to 3 attempts (1 s and 2 s back-off), so an unreachable controller with the default 30 takes a little over 90 s |
| `UniFi API request failed (RequestError)` | On 1.4.1 and older this covers TLS and connection failures. Re-run with `-vvv`; check TLS trust, `url` and reachability |
| `HTTP 429 (too many requests)` or a login rate-limit message | Too many logins or reads. Wait, enable caching or raise `cache_timeout`, or use an API key, which has no login; do not retry in a loop |
| `... redirected the request; redirects are not followed` | `url` points at a host or port that redirects (a proxy, another hostname). Use the controller's own HTTPS origin |
| `This plugin requires a UniFi OS controller` | Legacy Network controller without UniFi OS; not supported |
| aiounifi "not compatible" error naming versions | Read the quoted import error first. `No module named X` means a missing dependency: reinstall aiounifi in the Ansible Python. Otherwise aiounifi changed its API: install the `requirements.txt` floor or upgrade the collection |
| `Malformed UniFi record ...; set strict_records: false to skip it` | A controller record is missing required fields. Report it upstream with a sanitised record before turning the check off |
| `Conflicting UniFi records for MAC ...` | The controller returned two different records for one MAC. `strict_records` does not skip it; report it upstream |
| `UniFi hostname collision for ...; rename the hosts ...` | `hostname_collision: fail` is set. Rename the hosts in UniFi or use `hostname: mac` |
| `Nothing to fetch from UniFi: enable clients or devices` | `exclude_clients: true` without devices enabled |
| Empty or short inventory, no error | `last_seen_minutes` too small, wrong `site`, `filters` excluding everything, devices not enabled, a stale cache, or hosts with no usable address (offline with `allow_historical_addresses: false`, or link-local IPv6 only) |
| Host has the wrong or an old IP | Check `address_source`; set `allow_historical_addresses: false` or take the address from another source |
| Hostname changed or has a MAC suffix | Friendly name renamed or colliding. Read the warning; use `hostname: mac` for stable names |

## Reporting a bug

Collect: `ansible-galaxy collection list aioue.network`, `ansible --version`, `python -m pip show aiounifi aiohttp`, controller model and firmware, a sanitised inventory file, and the error from `ansible-inventory -i <file> --graph -vvv`. Redact credentials, cookies, controller hostnames, MACs and private addresses before posting. Security issues go through the repo's `SECURITY.md`, not a public issue.

## Changing the plugin

Only when working in a checkout of aioue/ansible-unifi-inventory: the code is in `plugins/inventory/unifi.py`. Follow `CONTRIBUTING.md`: Ruff and Vulture, `pytest tests/unit tests/integration -q`, the artifact test and `ansible-test sanity`. Update the `DOCUMENTATION` block for any option change and add a `CHANGELOG.md` entry for anything a user would notice. Tests use a fake controller; never point them at a real one.
