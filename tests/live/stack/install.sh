#!/usr/bin/env bash
# Install UniFi OS Server on the machine this runs on, as root.
#
# Runs inside the throwaway Lima VM, or directly on a disposable CI runner. Never
# on a workstation: it installs a systemd service and a podman image as root.
# stack.sh copies it to the target and runs it there.
#
# The release comes from Ubiquiti's firmware API, which publishes each
# installer's URL and sha256. By default that is the newest release-channel
# build, so the scheduled job meets a new UniFi OS Server within a week of its
# release. UNIFI_LIVE_UOS_VERSION (for example 6.0.24) pins one instead.
#
# Writes the installed version to /var/lib/unifi-live/uos-version.

set -euo pipefail

API="https://fw-update.ui.com/api"
WORKDIR="/var/cache/unifi-live"
STATE="/var/lib/unifi-live"

case "$(uname -m)" in
    x86_64) platform="linux-x64" ;;
    aarch64 | arm64) platform="linux-arm64" ;;
    *) echo "no UniFi OS Server build for $(uname -m)" >&2; exit 1 ;;
esac

filters="filter=eq~~product~~unifi-os-server&filter=eq~~platform~~${platform}"
if [ -n "${UNIFI_LIVE_UOS_VERSION:-}" ]; then
    query="$API/firmware?${filters}&filter=eq~~version~~v${UNIFI_LIVE_UOS_VERSION#v}"
else
    query="$API/firmware-latest?${filters}&filter=eq~~channel~~release"
fi

# One line: version, sha256, download URL.
read -r version sha256 url < <(
    curl -fsS --retry 3 "$query" | python3 -c '
import json, sys
firmware = json.load(sys.stdin)["_embedded"]["firmware"]
if not firmware:
    sys.exit("the firmware API listed no matching UniFi OS Server build")
build = firmware[0]
print(build["version"].lstrip("v"), build["sha256_checksum"], build["_links"]["data"]["href"])
'
)
echo "UniFi OS Server $version ($platform)"

mkdir -p "$WORKDIR" "$STATE"
installer="$WORKDIR/uos-$version-$platform"
if [ ! -f "$installer" ] || ! echo "$sha256  $installer" | sha256sum -c --status; then
    echo "downloading $url"
    curl -fL --retry 3 -o "$installer.part" "$url"
    mv "$installer.part" "$installer"
fi
echo "$sha256  $installer" | sha256sum -c --quiet || {
    echo "installer checksum mismatch" >&2
    exit 1
}
chmod +x "$installer"

# The installer asks "Proceed? (y/N)" and aborts when stdin is not a terminal.
printf 'y\n' | "$installer"

echo "$version" > "$STATE/uos-version"
systemctl is-enabled uosserver.service
