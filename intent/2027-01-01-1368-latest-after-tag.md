---
status: approved
issue: 1368
---

# Intent: `latest` moves only for a release that exists

## Problem

`release.yml` pushes `:latest` and `:latest-rmux` in its build steps, before signing, attesting, tagging and releasing.
A run that fails after the push leaves `latest` on a build that has no release. A rerun of an old run that never made
its tag passes the tag check (the tag is free) and pushes its old build over newer `latest` images. The check that
refuses a superseded version runs only when the tag exists (`.github/scripts/check-release-tag.sh`).

## Proposed outcome

- `latest` and `latest-rmux` are moved by a release only after its GitHub release exists, to a signed, attested digest.
- A version older than a tagged one is refused before any image is pushed.
- A failed build still leaves no tag and no release (#104), and a rerun still works (#1364).

## Affected

`.github/workflows/release.yml`, `.github/scripts/check-release-tag.sh`, people who pull `latest*`.

## Constraints

Signatures and attestations belong to digests, so moving a tag must not change the digest. The cluster must not be
touched: it deploys `sha-` tags from `deploy.yml`.

## Open questions

1. `deploy.yml` also pushes `:latest` on every push to `main`, so `latest` is the newest main build, not the newest
   release. Should it stop? AIFactory and TFactory do the same. Proposed: leave it, not part of #1368.
