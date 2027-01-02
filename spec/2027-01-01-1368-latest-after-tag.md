---
status: approved
issue: 1368
intent: intent/2027-01-01-1368-latest-after-tag.md
---

# Spec: `latest` moves only for a release that exists

## Design

1. `check-release-tag.sh`: the "a newer version is tagged" refusal also applies when the tag is free. It runs in the
   existing step, before any push. It refuses only when the highest `vX.Y.Z` tag sorts above the requested one.
2. `release.yml`: the two build steps push only `:vX.Y.Z` and `:vX.Y.Z-rmux`.
3. `release.yml`: a new step after "Create GitHub release" points `latest` and `latest-rmux` at the built digests with
   `docker buildx imagetools create`, then reads each tag back and fails if its digest differs from the built one
   (the signature and attestations would not cover it). On failure it prints the two commands to run by hand, because a
   rerun is refused once the release exists.

The release concurrency group already runs releases one at a time.

## Order compared with AIFactory and TFactory

Both make the tag and release first and then build and push, `latest` included (AIFactory has the same check script as
PFactory). So in both, `latest` moves only after the release exists, and this design takes that rule. Their full order is
not taken:

- a failed build would leave a tag and a release without images, which #104 removed here;
- the script then refuses the rerun ("already has a release");
- it does not close this issue's hole: an old run that never tagged still finds its tag free. AIFactory has the same
  hole (follow-up there, not part of this change).

## What each consumer sees between build and release

| Consumer | Reads | Today | After |
|---|---|---|---|
| ArgoCD / cluster | `sha-<short>` pinned in factory-gitops | unaffected | unaffected |
| Kyverno admission | signature of the deployed digest | unaffected | unaffected |
| Helm chart default | `ghcr.io/dataseeek/pfactory:<appVersion>` | not this tag | not this tag |
| `docker-compose.yml` | a local build | unaffected | unaffected |
| someone pulling `latest` | `latest` | the new build, unsigned and unreleased | the old value until the release exists, then the signed new digest |
| someone pulling `latest-rmux` | only `release.yml` writes it | as above | previous release until the new one exists |
| someone pulling `:vX.Y.Z` | version tag | visible before signing | unchanged |

`deploy.yml` keeps writing `latest` on each push to `main`, before it signs (open question in the intent). On a release
merge both workflows run, and whichever writes last wins; both build the same commit.

## Alternatives rejected

- Only the script change: closes the old-rerun case, but a failed release still leaves `latest` on an unreleased build.
- Only moving `latest`: an old never-tagged rerun would still create an old tag and release.
- AIFactory's full order: see above.

## Risks

- A retag that changes the digest: the read-back fails the run.
- The move fails after the release: `latest` stays old (safe); finished by hand with the printed commands.
- A newer version that was never tagged does not block an older rerun; since it never moved `latest`, nothing newer is
  overwritten by a release.

## Verification

Script tests with a local origin; workflow tests that read `release.yml` for tags and step order. The real retag can
only be seen at the next release: compare the digests of `latest` and `:vX.Y.Z`.
