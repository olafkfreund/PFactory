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
  - .github/scripts/move-latest.sh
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

Known limit: `deploy.yml` keeps pushing `latest` on every push to `main`, before it signs. So `latest` is not a release
pointer, and on a release merge whichever workflow writes last wins.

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

- The spec says the release concurrency group already runs releases one at a time. It did not: it was per ref. It is now
  one group, `release`, for the repository.
- The move of `latest*` is a script, `.github/scripts/move-latest.sh`, so a half-done move can be repeated by hand. It
  checks for a newer tag again, and is the last step, after the SBOM upload.
- Only plain x.y.z versions are released (no tag, release or `package.json` version has ever had a suffix).

- The superseded check now stands once, before the tag is looked up, for both the free and the existing tag; with a
  newer version tagged it is reported ahead of "already has a release" or "another commit".

- After the second review: only the newest tag itself may hold `latest`, and the retry
  checks the tags again after the move. A release that passes a retry by hand in between is
  reported as an error, not prevented.

## Evidence

- Review r2: `tests/test_release_scripts.py` → 47 passed, two new tests
- Review r1 red: 15 failed, 30 passed; green: `tests/test_release_scripts.py` → 45 passed

- 1-2 red: `tests/test_release_scripts.py` → 7 failed, 27 passed
- 1-2 green: the same file, 8 workers → 34 passed
- `actionlint` on `release.yml`: one style note on an older step (line 53); ruff check and format clean
- Not proven before a real release: that the retag keeps the digest (the step fails if it does not)

## Review triage

- codex-diff r1: 4 findings
- codex-diff r1 F1 [blocker] releases on different refs can run side by side => fixed (.github/workflows/release.yml)
- codex-diff r1 F2 [blocker] sort -V puts a pre-release after its final version => fixed (.github/scripts/check-release-tag.sh)
- codex-diff r1 F3 [blocker] a failed retag cannot be recovered safely => fixed (.github/scripts/move-latest.sh)
- codex-diff r1 F4 [blocker] a failed alias move skips the SBOM upload => fixed (.github/workflows/release.yml)
- codex-diff r2: 3 findings
- codex-diff r2 F1 [blocker] a retry by hand runs outside the release queue => fixed (.github/scripts/move-latest.sh)
- codex-diff r2 F2 a withdrawn tag can still get latest => fixed (.github/scripts/move-latest.sh)
- codex-diff r2 F3 GitHub keeps one pending run per group => rejected: a dispatch from another branch while a release runs and another waits is rare, and the dropped run shows as cancelled and can be rerun
