#!/usr/bin/env bash
# May the Release workflow release this version? Only when no newer version is
# tagged, and the tag is free or is on this commit with no release page yet (a
# rerun after a half-made release). Writes exists=true|false to $GITHUB_OUTPUT.
# --commit-only, right before the release page is made: the tag must be on origin
# and on this commit (it may have moved during a long build).
#
# Usage: check-release-tag.sh [--commit-only] <version>
set -euo pipefail

commit_only=false
if [ "${1:-}" = "--commit-only" ]; then
  commit_only=true
  shift
fi
version="${1-}"
# The superseded check below compares x.y.z; `sort -V` puts 1.2.3-rc.1 after 1.2.3.
if ! [[ "${version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "::error::'${version}' is not a plain x.y.z version, this workflow releases only those."
  exit 1
fi
tag="v${version}"

# A rerun of an old release would push its images over latest*, tag made or not.
if ! "${commit_only}"; then
  all="$(git ls-remote --tags origin 'refs/tags/v*')"
  highest="$(printf '%s\n' "${all}" | sed -nE 's#.*refs/tags/(v[0-9]+\.[0-9]+\.[0-9]+)$#\1#p' | sort -V | tail -n 1)"
  if [ "$(printf '%s\n' "${highest}" "${tag}" | sort -V | tail -n 1)" != "${tag}" ]; then
    echo "::error::${tag} is superseded by ${highest}, nothing released."
    exit 1
  fi
fi

refs="$(git ls-remote --tags origin "refs/tags/${tag}" "refs/tags/${tag}^{}")"
if [ -z "${refs}" ]; then
  if "${commit_only}"; then
    echo "::error::Tag ${tag} is not on origin, no release made."
    exit 1
  fi
  echo "Tag ${tag} is available."
  echo "exists=false" >> "${GITHUB_OUTPUT}"
  exit 0
fi

# An annotated tag has a peeled "^{}" line naming its commit; a light one has one line.
commit="$(printf '%s\n' "${refs}" | awk '/\^\{\}$/ {peeled=$1} !/\^\{\}$/ {direct=$1} END {print peeled ? peeled : direct}')"
if [ "${commit}" != "$(git rev-parse HEAD)" ]; then
  echo "::error::Tag ${tag} already exists on origin, on another commit (${commit})."
  echo "::error::Bump the version again or delete the tag with: git push origin :refs/tags/${tag}"
  exit 1
fi

if "${commit_only}"; then
  exit 0
fi

if out="$(gh release view "${tag}" 2>&1)"; then
  echo "::error::Tag ${tag} already has a release. Bump the version again."
  exit 1
fi
case "${out}" in
  *"release not found"*) ;;
  *)
    echo "::error::Could not check whether ${tag} has a release: ${out}"
    exit 1
    ;;
esac

echo "Tag ${tag} is on this commit and has no release; the tag step is skipped."
echo "exists=true" >> "${GITHUB_OUTPUT}"
