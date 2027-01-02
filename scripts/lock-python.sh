#!/usr/bin/env bash
# Renew requirements.lock, the exact Python packages of the image, CI and the developer shell.
#   scripts/lock-python.sh              after a change in a requirements.txt
#   scripts/lock-python.sh -U           all packages to their newest versions
#   scripts/lock-python.sh -P <name>    one package
#   scripts/lock-python.sh --check      fail when the lock does not match; changes nothing
set -euo pipefail
cd "$(dirname "$0")/.."

lock() { # <output> [uv arguments]
  local out=$1
  shift
  # The override leaves out real_ladybug: the base image builds its wheel (Factory#4000).
  uv pip compile -q --universal --python-version 3.15 --generate-hashes \
    --override .github/uv-overrides.txt --custom-compile-command scripts/lock-python.sh "$@" \
    apps/backend/requirements.txt apps/web-server/requirements.txt -o "$out"
}

if [ "${1:-}" = --check ]; then
  # The committed lock is the preference, so a new release on PyPI changes nothing here.
  fresh=$(mktemp)
  trap 'rm -f "$fresh"' EXIT
  cp requirements.lock "$fresh"
  lock "$fresh"
  # Without the comments: another uv version may word them differently.
  diff <(grep -v '^ *#' requirements.lock) <(grep -v '^ *#' "$fresh") || {
    echo "::error::requirements.lock does not match; run scripts/lock-python.sh and commit it" >&2
    exit 1
  }
else
  lock requirements.lock "$@"
fi
