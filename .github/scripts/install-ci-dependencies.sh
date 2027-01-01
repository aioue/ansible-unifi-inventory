#!/usr/bin/env bash
# Test declared floors as well as pip's latest compatible resolution.
set -euo pipefail
MODE="${1:-latest}"
FILTERING=community.library_inventory_filtering_v1
# From its release tags on GitHub, not from Galaxy: Galaxy answered 503 from 27 to
# 30 December 2026, which failed every CI, Live and Dependabot run for four days.
# test-artifact.sh and prepare-collection-tree.sh copy what this installs.
FILTERING_REPO=https://github.com/ansible-collections/community.library_inventory_filtering
case "$MODE" in
  minimum)
    CONSTRAINTS="$(mktemp "${TMPDIR:-/tmp}/unifi-constraints.XXXXXX")"
    sed '/^[A-Za-z]/!d; s/>=/==/' requirements.txt requirements-dev.txt tests/unit/requirements.txt > "$CONSTRAINTS"
    python -m pip install -r requirements-dev.txt -c "$CONSTRAINTS"
    # galaxy.yml promises a floor for the collection dependency too. Install
    # exactly it, so this leg tests that floor and not the newest release.
    FLOOR="$(sed -n "s/^  ${FILTERING}: \"*>=\([0-9][0-9.]*\)\"*\$/\1/p" galaxy.yml)"
    if [ -z "$FLOOR" ]; then
      echo "galaxy.yml declares no ${FILTERING} >= floor" >&2
      exit 1
    fi
    VERSION="$FLOOR"
    ;;
  latest)
    python -m pip install -r requirements-dev.txt
    VERSION="$(git ls-remote --tags --refs "$FILTERING_REPO" \
      | sed -n 's|.*refs/tags/\([0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*\)$|\1|p' | sort -V | tail -n 1)"
    if [ -z "$VERSION" ]; then
      echo "No release tags found at $FILTERING_REPO" >&2
      exit 1
    fi
    ;;
  *) echo "Unknown dependency mode: $MODE" >&2; exit 1 ;;
esac
ANSIBLE_COLLECTIONS_PATH="$PWD/tests/_ansible_collections" \
  ansible-galaxy collection install "git+${FILTERING_REPO},${VERSION}" -p tests/_ansible_collections --force
