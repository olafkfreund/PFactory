---
status: approved
issue: 1368
spec: spec/2027-01-01-1368-latest-after-tag.md
tiers:
  1: "heavy — deployment: decides which versions may push images"
  2: "heavy — deployment: which digest `latest` points to; only proven at a real release"
  3: "light — changelog line"
reviewers:
  - codex (diff)
files:
  - intent/2027-01-01-1368-latest-after-tag.md
  - spec/2027-01-01-1368-latest-after-tag.md
  - plan/2027-01-01-1368-latest-after-tag.md
  - .github/scripts/check-release-tag.sh
  - .github/workflows/release.yml
  - tests/test_release_scripts.py
  - CHANGELOG.md
dependencies: []
---

# Plan: `latest` moves only for a release that exists (#1368)

## Approved decisions (from the spec)

Keep PFactory's order (build, sign, attest, verify, tag, release). Refuse a superseded version also when the tag is free.
Push only version tags in the builds; move `latest*` after the release, by digest, and read it back.
`deploy.yml` is not changed.

## Steps

1. Script: compare with the highest tag before the "tag is free" exit, refuse only when it is higher; skip under
   `--commit-only` → verify by script tests: free tag with a higher tag refused; free tag with lower or no tags passes;
   existing cases unchanged
   Deps: none
   Traps: `test_tag_absent_passes` uses `v1.2.30` as its "other" tag, which is now newer than 1.2.3: use a tag that
   shares the prefix and is not newer (`v1.2.3-rc1`); `sort -V` order, not text order
   Skills: none
2. Workflow: drop `:latest` and `:latest-rmux` from the build steps; add the move step after the release with
   `imagetools create` and the digest read-back → verify by tests reading `release.yml` (no `latest` before the release
   step, the move uses both build digests) and `actionlint` if available
   Deps: 1
   Traps: `if:` on `should_release` like its neighbours; the read-back must fail on an empty answer
   Skills: none
3. CHANGELOG under Unreleased
   Deps: 2
   Traps: none
   Skills: none

## Tests

`tests/test_release_scripts.py`, red first; ruff check and format.

## Rollback

Revert the merge commit. A `latest` left behind is moved with `docker buildx imagetools create`.

## Deviations

## Evidence

## Review triage
