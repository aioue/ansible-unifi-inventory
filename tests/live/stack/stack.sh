#!/usr/bin/env bash
# Start and stop a throwaway UniFi OS Server for the live suite in tests/live/.
#
# Usage: tests/live/stack/stack.sh {up|down|purge|status|logs|shell}
#
#   up      install UniFi OS Server, create the accounts, adopt the emulated
#           devices, and write tests/live/stack/.env for the suite
#   down    stop it, keeping everything for the next `up`
#   purge   delete it and everything in it
#   status  what is running
#   logs    follow the console's service log
#   shell   a shell on the machine it runs on
#
# Where it runs is UNIFI_LIVE_TARGET:
#
#   lima    (default) a Lima VM named unifi-live, so nothing is installed on the
#           workstation itself. The console is forwarded to 127.0.0.1:11443.
#   host    this machine, as root. Only for a disposable Linux CI runner, and
#           refused unless CI=true.
#
# Credentials are generated here and written to .env (not committed), so the
# suite needs no secrets. UNIFI_LIVE_UOS_VERSION pins a UniFi OS Server release
# (default: the newest on the release channel).

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${UNIFI_LIVE_TARGET:-lima}"
VM="unifi-live"
URL="https://127.0.0.1:11443"
ENV_FILE="$HERE/.env"
TARGET_DIR="/var/lib/unifi-live"

# Software UniFi devices that inform and get adopted like hardware. Pinned by
# release and digest, so a rebuilt tag shows up as a change here.
EMU_IMAGE="ghcr.io/jamesbraid/unifi-emu:0.6.1@sha256:6dbc4ebe7d1a965b4721b6e330aa238d5fd995cfb2c9c418164fba0219b55ceb"
EMU_NAME="unifi-live-emu"
# The emulator informs to informproxy.py on this port, which adds the clients in
# clients.json and forwards to the console's inform port, 8080.
PROXY_PORT=8081

log() { printf '  %s\n' "$*" >&2; }
die() { log "$*"; exit 1; }

case "$TARGET" in
    lima) command -v limactl >/dev/null || die "limactl not found; install Lima (brew install lima)" ;;
    host)
        [ "$(uname -s)" = Linux ] || die "UNIFI_LIVE_TARGET=host needs Linux"
        [ "${CI:-}" = true ] || die "UNIFI_LIVE_TARGET=host installs a root service on this machine; only for CI (CI=true)"
        ;;
    *) die "UNIFI_LIVE_TARGET must be lima or host" ;;
esac

# Runs a command on the target, as the target's ordinary user.
on_target() {
    if [ "$TARGET" = lima ]; then
        limactl shell --workdir / "$VM" -- "$@"
    else
        "$@"
    fi
}

# Copies a file to the target.
to_target() {
    if [ "$TARGET" = lima ]; then
        limactl copy "$1" "$VM:$2"
    else
        cp "$1" "$2"
    fi
}

vm_status() { limactl list --format '{{.Status}}' "$VM" 2>/dev/null | head -1; }
vm_exists() { grep -qx "$VM" <<<"$(limactl list --format '{{.Name}}' 2>/dev/null)"; }

target_up() {
    if [ "$TARGET" = host ]; then
        # The installer needs podman with pasta; the inform proxy needs the
        # system python's cryptography package.
        sudo DEBIAN_FRONTEND=noninteractive apt-get update -q
        sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq podman passt uidmap python3-cryptography
        return
    fi
    if ! vm_exists; then
        log "creating the VM"
        limactl start --name="$VM" --tty=false "$HERE/lima.yaml"
    elif [ "$(vm_status)" != Running ]; then
        log "starting the VM"
        limactl start "$VM"
    fi
}

installed() { on_target test -f /etc/systemd/system/uosserver.service; }

# Reads one KEY=value from .env.
env_value() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | head -1; }

write_credentials() {
    [ -n "$(env_value UNIFI_LIVE_PASSWORD)" ] && return
    umask 077
    python3 - "$ENV_FILE" "$URL" <<'PY'
import secrets, sys
path, url = sys.argv[1:]
with open(path, "w") as env:
    env.write(f"UNIFI_LIVE_URL={url}\n")
    env.write("UNIFI_LIVE_USERNAME=live-admin\n")
    # Letters, digits and a symbol: the console asks for a mix.
    env.write(f"UNIFI_LIVE_PASSWORD=Lv-{secrets.token_urlsafe(18)}\n")
PY
}

wait_for_console() {
    log "waiting for the console at $URL"
    for _ in $(seq 1 90); do
        curl -sk -o /dev/null --max-time 5 "$URL/" && return 0
        sleep 5
    done
    die "the console did not answer; see: $0 status, $0 logs"
}

# Runs informproxy.py as a transient systemd unit, so it outlives this script
# and is gone after a reboot (when `up` starts it again). Restarted on every
# `up`, so an edited clients.json or informproxy.py takes effect.
start_proxy() {
    # A running unit, or one that exited (it stays loaded), blocks systemd-run.
    on_target sudo systemctl stop unifi-live-inform-proxy >/dev/null 2>&1 || true
    on_target sudo systemctl reset-failed unifi-live-inform-proxy >/dev/null 2>&1 || true
    on_target mkdir -p /tmp/unifi-live
    to_target "$HERE/informproxy.py" /tmp/unifi-live/informproxy.py
    to_target "$HERE/clients.json" /tmp/unifi-live/clients.json
    on_target sh -c 'sudo install -D -m 0644 -t /opt/unifi-live /tmp/unifi-live/informproxy.py /tmp/unifi-live/clients.json'
    on_target sh -c "sudo systemd-run --quiet --unit unifi-live-inform-proxy --uid \"\$(id -u)\" \
        /usr/bin/python3 /opt/unifi-live/informproxy.py $PROXY_PORT http://127.0.0.1:8080/inform \
        \"\$HOME/unifi-live-emu\" /opt/unifi-live/clients.json"
    # A proxy that dies at start leaves the devices informing to nothing.
    sleep 2
    on_target sudo systemctl is-active --quiet unifi-live-inform-proxy || {
        on_target sudo journalctl -u unifi-live-inform-proxy --no-pager -n 20 >&2 || true
        die "the inform proxy did not start; its log is above"
    }
    log "the inform proxy is running"
}

emu_running() { [ "$(on_target podman inspect --format '{{.State.Running}}' "$EMU_NAME" 2>/dev/null)" = true ]; }

# Starts the device fleet on the target and waits for the emulator's own adopter
# to report every device connected. The emulator keeps each device's inform key
# in a state directory, so a fleet stopped by `down` comes back adopted.
start_devices() {
    start_proxy
    if emu_running; then
        log "the device emulator is already running"
        return
    fi
    local envfile
    envfile="$(mktemp)"
    {
        printf 'SIM_DEVICES=%s\n' "$(tr -d '\n' < "$HERE/devices.json")"
        printf 'SIM_STATE_DIR=/state\n'
        printf 'SIM_ADOPT=1\nSIM_ADOPT_URL=%s\nSIM_ADOPT_DIALECT=unifios\n' "$URL"
        printf 'SIM_ADOPT_USERNAME=%s\nSIM_ADOPT_PASSWORD=%s\n' \
            "$(env_value UNIFI_LIVE_USERNAME)" "$(env_value UNIFI_LIVE_PASSWORD)"
    } > "$envfile"
    on_target mkdir -p "/tmp/unifi-live"
    to_target "$envfile" /tmp/unifi-live/emu.env
    rm -f "$envfile"
    # $HOME is the target user's, so it expands on the target, not here.
    # shellcheck disable=SC2016
    on_target sh -c 'mkdir -p "$HOME/unifi-live-emu" && chmod 600 /tmp/unifi-live/emu.env'
    on_target podman rm -f "$EMU_NAME" >/dev/null 2>&1 || true
    log "starting the device emulator"
    # Host networking: the emulator only makes outbound requests, to the inform
    # port and the console on loopback.
    on_target sh -c "podman run -d --network=host --name $EMU_NAME \
        --env-file /tmp/unifi-live/emu.env -v \"\$HOME/unifi-live-emu:/state:Z\" \
        $EMU_IMAGE -inform http://127.0.0.1:$PROXY_PORT/inform >/dev/null && rm -f /tmp/unifi-live/emu.env"
    for _ in $(seq 1 120); do
        if grep -q 'adopt: all [0-9]* devices connected' <<<"$(on_target podman logs "$EMU_NAME" 2>&1)"; then
            log "the devices are adopted and connected"
            return
        fi
        emu_running || break
        sleep 5
    done
    on_target podman logs --tail 40 "$EMU_NAME" >&2 || true
    die "the devices were not adopted; the emulator log is above"
}

run_setup() {
    (cd "$HERE" && UNIFI_LIVE_URL="$URL" \
        UNIFI_LIVE_USERNAME="$(env_value UNIFI_LIVE_USERNAME)" \
        UNIFI_LIVE_PASSWORD="$(env_value UNIFI_LIVE_PASSWORD)" python3 setup.py "$1")
}

cmd_up() {
    target_up
    if ! installed; then
        log "installing UniFi OS Server (downloads about 750MB)"
        on_target sudo mkdir -p "$TARGET_DIR"
        to_target "$HERE/install.sh" /tmp/unifi-live-install.sh
        on_target sudo env "UNIFI_LIVE_UOS_VERSION=${UNIFI_LIVE_UOS_VERSION:-}" bash /tmp/unifi-live-install.sh
    elif [ -n "${UNIFI_LIVE_UOS_VERSION:-}" ]; then
        local installed_version
        installed_version="$(on_target cat "$TARGET_DIR/uos-version" 2>/dev/null || true)"
        [ "$installed_version" = "${UNIFI_LIVE_UOS_VERSION#v}" ] ||
            die "UniFi OS Server ${installed_version:-of unknown version} is installed, not $UNIFI_LIVE_UOS_VERSION; run $0 purge first"
    fi
    on_target sudo systemctl start uosserver.service
    wait_for_console
    write_credentials
    log "creating the owner account"
    run_setup account
    start_devices
    log "configuring the site and waiting for the clients"
    run_setup site
    local version
    version="$(on_target cat "$TARGET_DIR/uos-version")"
    # The console reports the Network application's version but not its own, so
    # the suite reads the installed UniFi OS Server version from here.
    sed -i.bak '/^UNIFI_LIVE_UOS_INSTALLED=/d' "$ENV_FILE" && rm -f "$ENV_FILE.bak"
    printf 'UNIFI_LIVE_UOS_INSTALLED=%s\n' "$version" >> "$ENV_FILE"
    log "UniFi OS Server $version is up at $URL"
    log "credentials: $ENV_FILE (not committed)"
    log "next: pytest tests/live"
}

cmd_down() {
    if [ "$TARGET" = host ]; then
        on_target podman stop "$EMU_NAME" >/dev/null 2>&1 || true
        sudo systemctl stop unifi-live-inform-proxy 2>/dev/null || true
        sudo systemctl stop uosserver.service || true
        return
    fi
    [ "$(vm_status)" = Running ] || { log "the VM is not running"; return; }
    limactl stop "$VM" >/dev/null || die "the VM did not stop"
    log "stopped the VM"
}

cmd_purge() {
    if [ "$TARGET" = host ]; then
        # The runner is thrown away after the job; stopping is enough.
        cmd_down
    elif vm_exists; then
        limactl delete -f "$VM" >/dev/null || die "the VM could not be deleted"
        log "deleted the VM and everything in it"
    else
        log "no VM"
    fi
    # The accounts died with the console, so the credentials would only mislead.
    rm -f "$ENV_FILE"
}

cmd_status() {
    if [ "$TARGET" = lima ]; then
        vm_exists || { log "no VM"; return; }
        printf '  vm:         %s\n' "$(vm_status)"
        [ "$(vm_status)" = Running ] || return 0
    fi
    printf '  uosserver:  %s\n' "$(on_target systemctl is-active uosserver.service 2>/dev/null || true)"
    printf '  version:    %s\n' "$(on_target cat "$TARGET_DIR/uos-version" 2>/dev/null || echo unknown)"
    printf '  emulator:   %s\n' "$(emu_running && echo running || echo stopped)"
    printf '  proxy:      %s\n' "$(on_target systemctl is-active unifi-live-inform-proxy 2>/dev/null || true)"
    if curl -sk -o /dev/null --max-time 5 "$URL/"; then
        printf '  console:    %s answers\n' "$URL"
    else
        printf '  console:    not answering on %s\n' "$URL"
    fi
}

case "${1:-}" in
    up) cmd_up ;;
    down) cmd_down ;;
    purge) cmd_purge ;;
    status) cmd_status ;;
    logs) on_target sudo journalctl -fu uosserver.service ;;
    shell) if [ "$TARGET" = lima ]; then limactl shell "$VM"; else die "already on the host"; fi ;;
    *) log "usage: $0 {up|down|purge|status|logs|shell}"; exit 2 ;;
esac
