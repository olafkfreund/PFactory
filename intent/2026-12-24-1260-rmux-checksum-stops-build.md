---
status: approved
issue: 1260
author: olafkfreund
---

# Intent: a wrong rmux checksum stops the image build, and the download is retried (#1260)

## Problem

With `WITH_RMUX=true` the image build downloads the rmux archive and checks its
SHA-256. The `RUN` has no `set -e` and joins its commands with `;`. A wrong
checksum prints an error, and the archive is unpacked and installed anyway. The
release builds one image this way (`.github/workflows/release.yml:194`).

The download has no retry, so one temporary refusal (HTTP 429 or a 5xx) fails the build.

Shown on a copy of the current code: the Dockerfile's own step, run with `sh` and
a fake download, installs from an archive with a wrong checksum and exits 0.

## Proposed outcome

- **O1.** A wrong checksum stops the step before the archive is unpacked.
- **O2.** A failed download stops the step before the archive is unpacked.
- **O3.** A failed unpack fails the step and installs nothing.
- **O4.** An archive without an `rmux` binary fails the step, a right archive installs `rmux`, and `WITH_RMUX=false` does nothing.
- **O5.** `curl` tries the download again after a temporary refusal.

## Affected users and systems

The release build of the image with rmux. The default image runs no command of
the changed branch.

## Constraints

The same change as olafkfreund/AIFactory#2428 and olafkfreund/AIFactory#2429. No new
dependency. The test needs no docker and no internet.

## Open questions

None.
