---
status: approved
issue: 1284
intent: intent/2026-12-25-1284-compose-env-data.md
---

# Spec: compose .env and data folder ownership

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

1. `app.env_file: [{path: .env, required: false}]`. Needs Docker Compose 2.24.0,
   or `podman-compose` 1.2.0.
2. `app.environment` also fixes `HOME=/home/nonroot`, `APP_HOST=0.0.0.0`,
   `APP_PORT=3114`, `APP_PROJECTS_DATA_DIR=/home/nonroot/.pfactory` and
   `APP_BACKEND_PATH=/home/projects/MagesticAI/apps/backend`, next to
   `APP_DEBUG=false`. They must match the port mapping, the volume and the image.
   `HOME` holds the token and default database, so a `HOME` from `.env` would
   write them outside the volume. `PFACTORY_WORKSPACE_ROOT` (`HOME/.pfactory`),
   `PROJECT_WORKSPACE_ROOT` and `PFACTORY_WORKSPACES_DIR` (both its
   `workspaces` folder) are fixed at their defaults for the same reason.
3. `app.command` is a small `sh` script. If the data folder is not writable it
   prints the one `docker run ... chown -R 65532:65532` command and exits 1.
   Compose fills `${PFACTORY_DATA_DIR:-./data}` into it, inside a quoted heredoc.
   Otherwise it `exec`s the Dockerfile `CMD`. Nothing changes an owner by itself.
   Compose expands `~` in the volume source but not in this text, so the message
   and the guide say to write a leading `~` out.
4. `data/` in `.dockerignore`, `/data/` in `.gitignore`: the folder holds the
   token and database.
5. `server/config.py`: `CORS_ORIGINS` gets `NoDecode`, and the existing
   validator parses a JSON list with `json.loads`. Without this,
   pydantic-settings JSON-decodes the env value before the validator runs, and a
   comma list stops the server. `pydantic-settings>=2.7.0` (where `NoDecode`
   appeared); the floor was 2.0.0 and the image installs the latest.
6. `.env.example`, `ContainerAPP.md` (also its false base image, user, venv,
   data folder and `down -v` statements), `guides/shipping.md`, `CHANGELOG.md`.
   They say to upgrade with `up -d --build`, and that images built earlier may
   contain `./data`. In `.env.example` no comment follows an empty value:
   Compose would pass the comment on as the value.

## Alternatives rejected

- A root `data-init` service, a named volume, `user:` from a host-uid setting,
  starting as root and dropping: rejected for the reasons in AIFactory#2506
  (build order, silently empty data, a new setting, the 0600 token file).
- `chown` in the guide only: the reader who skips it gets a traceback loop.
- Telling users to write `APP_CORS_ORIGINS` as JSON only: the code and the
  example file both promise the comma form.
- `CORS_ORIGINS: str | list[str]` to avoid the version floor: invalid JSON would
  then be accepted as a plain string.

## Risks

- A first start on Linux needs one manual command. The log gives it.
- Values in `.env` that were ignored now apply. `APP_API_TOKEN` replaces the
  generated token. `APP_DISABLE_AUTH=true` stops the server unless
  `APP_ALLOW_INSECURE_AUTH=true`. An `APP_KMS_BACKEND` that cannot be built stops
  it. `DATABASE_URL` switches database. Host paths (`PFACTORY_*_DIR`) are read
  inside the container. Documented.
- `PFACTORY_TRIAGER_GIT_WRITE` and `PFACTORY_TRIAGER_PR_COMMENT` in `.env` start
  writing to git and pull requests. API keys can start metered billing (Graphiti
  embedders, or everywhere with `PFACTORY_ALLOW_API_KEYS`). Documented.
- A host path such as `PFACTORY_PLAN_STORE_DIR` now points inside the container
  but outside the volume: that data is lost on recreate. Documented.
- `docker compose up -d` after `git pull` reuses the old image, which stops on a
  comma-separated `APP_CORS_ORIGINS`. Documented: use `--build`.
- Images built before this change may contain `./data`. Documented.
- A `PATH` or `PYTHONPATH` line in `.env` replaces the image's value and breaks
  the agent CLIs or the server start. Documented as "do not set".
- Provider keys in `.env` now reach the container and the agents it starts. This
  is what `.env.example` says, and `docker inspect` can show them to anyone who
  already controls Docker.
- The check looks at the folder only. Root-owned files inside a writable folder
  still fail with `PermissionError`; the guide gives the same command.
- `podman-compose` older than 1.2.0 fails on the `env_file` form.

## Verification

- `tests/test_compose_file.py`: fails on the old files, passes on the new; runs
  the script on a writable and an unwritable folder.
- `docker compose config --quiet` with and without `.env`.
- Real starts with Docker and Podman after the merge (no containers before it).
