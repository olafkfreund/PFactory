---
status: approved
issue: 1284
author: olafkfreund
---

# Intent: docker compose passes .env to the app and says how to start on a fresh Linux host

## Problem

`docker-compose.yml` has no `env_file`. Compose uses `.env` only to fill `${...}`
in the file, and `.dockerignore` keeps `.env` out of the image. So the API token,
CORS origins, provider keys and other settings from `.env.example` never reach
the app.

The file also bind-mounts `./data` and runs the app as uid 65532. Rootful Docker
on Linux creates a missing `./data` owned by root. The server cannot write its
token file, exits, and `restart: unless-stopped` loops.

Both are still true at `448d7127` (dev). Once `.env` is passed, a third fault
shows: a comma-separated `APP_CORS_ORIGINS`, the form `.env.example` documents,
stops the server with `SettingsError`.

## Proposed outcome

- **O1.** A value set in `.env` reaches the app; with no `.env`, compose still works.
- **O2.** A data folder the app cannot write stops the app with the one command
  that fixes it, not a traceback.
- **O3.** A data folder that already works keeps working; no data is moved,
  deleted or re-owned.
- **O4.** The `.env` values the example file documents do not stop the server.
- **O5.** A real first start works with Docker and with Podman, after that one
  command where the folder needs it.

## Affected users and systems

People who run PFactory with `docker compose` or `podman-compose`. Not the Helm
chart. The CORS parsing fix also ships in the image.

## Constraints

- The same shape as AIFactory#2506, adapted to this repository.
- Works with rootful and rootless Docker and Podman.
- No secret value is printed.

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23: keep the
existing `./data` folder and lose nothing.
