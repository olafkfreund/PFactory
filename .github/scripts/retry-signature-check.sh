#!/usr/bin/env bash
# Retry a signature check: the registry can show a new signature some seconds late.
# 7 attempts, 10 s apart; the last one's exit code is the result, so nothing gets laxer.
#
# Usage: retry-signature-check.sh <command...>
set -uo pipefail

[ "$#" -gt 0 ] || { echo "::error::usage: retry-signature-check.sh <command...>"; exit 2; }

for attempt in 1 2 3 4 5 6; do
  "$@" && exit 0
  echo "::warning::signature check failed (attempt ${attempt} of 7); retrying in 10s" >&2
  sleep 10
done
"$@"
