#!/usr/bin/env bash
# Point latest and latest-rmux at a release's signed digests (#1368). By digest,
# so signatures and attestations still cover them. Safe to run again by hand
# (after `docker login ghcr.io`) when a release stopped halfway.
#
# Usage: move-latest.sh <version> <digest> <rmux-digest>
set -euo pipefail

usage="usage: move-latest.sh <version> <digest> <rmux-digest>"
version="${1:?$usage}"
digest="${2:?$usage}"
rmux_digest="${3:?$usage}"
repo="ghcr.io/${GITHUB_REPOSITORY_OWNER:-olafkfreund}/pfactory"

# First, so it is in the log whatever fails below.
echo "To retry: .github/scripts/move-latest.sh ${version} ${digest} ${rmux_digest}"

# Only the newest tagged version may hold latest.
must_be_newest() {
  local all highest
  all="$(git ls-remote --tags origin 'refs/tags/v*')"
  highest="$(printf '%s\n' "${all}" | sed -nE 's#.*refs/tags/(v[0-9]+\.[0-9]+\.[0-9]+)$#\1#p' | sort -V | tail -n 1)"
  if [ "${highest}" != "v${version}" ]; then
    echo "::error::The newest tag is ${highest:-missing}, not v${version}. $1"
    exit 1
  fi
}
must_be_newest "latest stays where it is."

failed=()
move() {
  local got
  docker buildx imagetools create -t "${repo}:$1" "${repo}@$2" || echo "Could not write ${repo}:$1."
  got="$(docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "${repo}:$1")" || got=""
  if [ "${got}" != "$2" ]; then
    echo "${repo}:$1 reads back as '${got}', not the signed $2."
    failed+=("$1")
  fi
}
move latest "${digest}"
move latest-rmux "${rmux_digest}"

if [ "${#failed[@]}" -gt 0 ]; then
  echo "::error::Could not move: ${failed[*]}. Retry with the command at the top of this step."
  exit 1
fi
# A retry by hand runs outside the workflow's queue: a release may have passed it.
must_be_newest "latest may now be too old: run the newest release's own retry command."
