#!/usr/bin/env bash
# Test declared floors as well as pip's latest compatible resolution.
set -euo pipefail
MODE="${1:-latest}"
FILTERING=community.library_inventory_filtering_v1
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
    COLLECTION="${FILTERING}:==${FLOOR}"
    ;;
  latest)
    python -m pip install -r requirements-dev.txt
    COLLECTION="$FILTERING"
    ;;
  *) echo "Unknown dependency mode: $MODE" >&2; exit 1 ;;
esac
ANSIBLE_COLLECTIONS_PATH="$PWD/tests/_ansible_collections" \
  ansible-galaxy collection install "$COLLECTION" -p tests/_ansible_collections
