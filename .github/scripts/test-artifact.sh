#!/usr/bin/env bash
# Exercise the same archive that will be published, including Ansible's plugin loader.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [ "$#" -ne 1 ]; then
  echo "Usage: test-artifact.sh path/to/collection.tar.gz" >&2
  exit 1
fi
ARTIFACT="$1"
python "$ROOT/.github/scripts/check-artifact.py" "$ARTIFACT"
COLLECTIONS="$(mktemp -d "${TMPDIR:-/tmp}/unifi-artifact.XXXXXX")"
export ANSIBLE_COLLECTIONS_PATH="$COLLECTIONS"
# The dependency is already in place, so this needs no Galaxy request.
FILTERING="$ROOT/tests/_ansible_collections/ansible_collections/community"
if [ ! -d "$FILTERING/library_inventory_filtering_v1" ]; then
  echo "Run .github/scripts/install-ci-dependencies.sh first: $FILTERING is missing" >&2
  exit 1
fi
mkdir -p "$COLLECTIONS/ansible_collections"
cp -R "$FILTERING" "$COLLECTIONS/ansible_collections/"
ansible-galaxy collection install "$ARTIFACT" -p "$COLLECTIONS"
export UNIFI_TEST_COLLECTIONS_PATH="$COLLECTIONS"
ansible-doc -t inventory aioue.network.unifi > /dev/null
cd "$ROOT"
pytest tests/unit tests/integration -q
