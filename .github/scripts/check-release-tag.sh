#!/usr/bin/env bash
# May the Release workflow release this version? Yes when the tag is free, or when
# it is on this commit and has no release page yet (a rerun after a half-made
# release). Writes exists=true|false to $GITHUB_OUTPUT.
#
# Usage: check-release-tag.sh <version>
set -euo pipefail

tag="v${1:?usage: check-release-tag.sh <version>}"

refs="$(git ls-remote --tags origin "refs/tags/${tag}" "refs/tags/${tag}^{}")"
if [ -z "${refs}" ]; then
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
