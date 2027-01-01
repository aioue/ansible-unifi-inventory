# Contributing

Pull requests are welcome. Keep changes focused and include a reproduction for bug fixes.

## Development setup

Use Python 3.13 or newer:

```bash
python3 -m venv .venv
source .venv/bin/activate
bash .github/scripts/install-ci-dependencies.sh latest
```

The dependency installer uses `requirements-dev.txt` and installs the collection dependency for source tests. Use `minimum` instead of `latest` to test declared dependency floors. No live controller is needed for the automated suite; the optional live suite is described under [Live tests](#live-tests).

## Checks

```bash
pre-commit run --all-files  # Ruff and Vulture; `pre-commit install` also runs it on each commit
pytest tests/unit tests/integration -q
ty check  # after pytest, which links the checkout into tests/_ansible_collections
mkdir -p dist
ansible-galaxy collection build --output-path dist/
bash .github/scripts/test-artifact.sh dist/aioue-network-*.tar.gz
bash .github/scripts/prepare-collection-tree.sh
SANITY_TREE="$(cat .sanity-tree-path)"
cd "$SANITY_TREE/ansible_collections/aioue/network"
ANSIBLE_COLLECTIONS_PATH="$SANITY_TREE" ansible-test sanity --local --python 3.14 --color no  # the version of your Python
```

Run `install-ci-dependencies.sh` first: the last two scripts copy the filtering collection it installs. Use a fresh output directory for each build. The artifact script checks package contents, installs the archive into a temporary collection path, and runs the suite against the installed plugin. Integration tests use a fake HTTP controller with real Ansible and aiounifi.

The sanity helper creates a fresh temporary child directory. `SANITY_ROOT`, if supplied, selects its parent; it never deletes the supplied directory. Temporary test trees remain available for inspection.

CI runs Ruff, Vulture (unused code in the plugin), source and installed-artifact tests, the ty type check (settings in `ty.toml`), and Ansible sanity three times: with the declared minimums on Python 3.13, and with the newest releases on Python 3.14 and 3.15. Ruff and Vulture are pinned in `.pre-commit-config.yaml` and ty in `requirements-dev.txt`, so every run and your checkout use the same ones. Add tests for changed behaviour, update the plugin's `DOCUMENTATION` block for options, and record user-visible changes in `CHANGELOG.md`.

Do not commit secrets, live inventory files, or `.env` files. Collection content uses GPL-3.0-or-later.

## Live tests

`tests/live/` runs the plugin against a real UniFi OS Server, so it catches what the fixture controller cannot: a Network application release that renames a field or changes the login. It is not part of the checks above and needs no secrets.

```bash
tests/live/stack/stack.sh up       # the first run downloads about 1.3GB
pytest tests/live -v -rs
tests/live/stack/stack.sh down     # stop, keeping the console for the next up
tests/live/stack/stack.sh purge    # delete it
```

`up` needs [Lima](https://lima-vm.io) (`brew install lima`). It runs UniFi OS Server in a Lima VM named `unifi-live` with the host's own architecture, so Apple silicon runs it natively, and forwards the console to `https://127.0.0.1:11443` only. It installs the newest release-channel build from Ubiquiti's firmware API and checks its published sha256; set `UNIFI_LIVE_UOS_VERSION=6.0.24` to pin one. It then creates the owner account with a generated password, a VLAN 10 network, and a WLAN, and starts [unifi-emu](https://github.com/oddparts/unifi-emu) with an access point and a switch, which adopt the way hardware does. `informproxy.py` adds the clients in `clients.json` to those devices' reports, because the emulator reports none. Credentials go to `tests/live/stack/.env`, which is not committed. `stack.sh status`, `logs` and `shell` help when something does not come up.

The console rate-limits logins. `up` logs in twice and a suite run three times, so running the suite again straight away usually skips every test with "the console refused the suite's login" (`-rs` shows it), or fails with "UniFi login rate limit reached"; wait a few minutes, or `purge` and `up` for a new console.

The pytest header names the UniFi OS Server and Network application versions under test. Without a running stack every live test is skipped. The API key tests create a one-hour key over the suite's own session, so they add no login, and delete it afterwards; they skip if the console has no keys route. The TOTP test also skips: UniFi OS offers two-factor login only to UI.com accounts, which a throwaway console cannot create. Set `UNIFI_LIVE_TOTP_USERNAME`, `UNIFI_LIVE_TOTP_PASSWORD` and `UNIFI_LIVE_TOTP_SECRET` to point it at such an account.

The `Live` workflow runs the same suite weekly, before each release (which waits for it to pass), on demand (with an optional version), and on pull requests that change `tests/live/`. On CI the runner is itself a throwaway machine, so `UNIFI_LIVE_TARGET=host` installs straight onto it. That mode refuses to run unless `CI=true`. The workflow is not a required check, so a broken stack does not block pull requests.

## Reporting bugs

Include the collection version (`ansible-galaxy collection list aioue.network`), Python/Ansible versions, dependency versions (`python -m pip show aiounifi aiohttp`), controller model/firmware, a sanitised inventory snippet, and the error from `ansible-inventory -i your.unifi.yml --graph -vvv`. Redact credentials, controller identifiers, and private addresses. Follow [SECURITY.md](SECURITY.md) for vulnerabilities.
