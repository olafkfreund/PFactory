---
status: approved
issue: 1260
intent: intent/2026-12-24-1260-rmux-checksum-stops-build.md
---

# Spec: a wrong rmux checksum stops the image build, and the download is retried (#1260)

## Design

Decided by the manager on the owner's pre-approval of 2026-12-23.

The rmux `RUN` (`Dockerfile:159`) starts with `set -eu;`, and its `curl` gets
`--retry 5 --retry-max-time 300`, as in AIFactory. Nothing else changes.

- Variables under `-u`: `WITH_RMUX`, `RMUX_VERSION` and `RMUX_SHA256_AMD64` are
  `ARG`s with defaults. `arch`, `target` and `sha` are assigned before use.
- `curl`, `sha256sum -c -` (last in its pipe), `mkdir` and `tar`: a failure now
  stops the step.
- `find ... -exec install`: returns 0 when nothing matched, and also when `install`
  failed. The last command, `rmux -V`, catches both, because the image has no other
  `rmux`; the old code did so too.
- `curl --retry` covers timeouts, 408, 429, 500, 502, 503 and 504. A 404 fails at once.
- The pinned SHA-256 is the one CI already checks with a stop
  (`.github/workflows/ci.yml:543`), so the new strictness rests on a tested value.

## Alternatives rejected

- `&&` in place of every `;`: a larger change, and easy to lose again.
- `SHELL` with `-e` for the whole file: changes every `RUN`.
- Sharing the test with AIFactory: it is one file, and no shared place for Dockerfile tests exists.

## Risks

A build with a wrong checksum that passed before now fails. That is the purpose.
A refused download can take up to five minutes longer before it fails.

## Verification

- O1 to O4: the Dockerfile's own step is run in a temporary folder with fake tools, one case each.
- O5: the step's `curl` has the retry flags.
