---
status: approved
issue: 1284
spec: spec/2026-12-25-1284-compose-env-data.md
tiers:
  1: "heavy — deployment file, secrets now reach the container"
  2: "standard — settings parsing, with a regression test"
  3: "light — documentation, checked by reading against the code"
reviewers:
  - agy (plan)  # step 1 is heavy
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-25-1284-compose-env-data.md
  - spec/2026-12-25-1284-compose-env-data.md
  - plan/2026-12-25-1284-compose-env-data.md
  - docker-compose.yml
  - .dockerignore
  - .gitignore
  - tests/test_compose_file.py
  - apps/web-server/server/config.py
  - apps/web-server/requirements.txt
  - .env.example
  - ContainerAPP.md
  - guides/shipping.md
  - CHANGELOG.md
  - docs/dev/environment-reference.md
dependencies: []
---

# Plan: compose .env and data folder ownership (#1284)

`docker-compose.yml` has no `env_file`, so `.env` never reaches the app, and a
root-owned `./data` makes uid 65532 crash in a loop. Same fix shape as
AIFactory#2506.

Decided by the manager on the owner's pre-approval of 2026-12-23:

- `env_file` `.env` with `required: false` (Docker Compose 2.24.0+,
  `podman-compose` 1.2.0+).
- `APP_HOST`, `APP_PORT`, `APP_DEBUG`, `APP_PROJECTS_DATA_DIR`,
  `APP_BACKEND_PATH` and `HOME` are fixed in `environment`, which wins over
  `.env`. `PATH`,
  `PYTHONPATH` and `APP_DEFAULT_SHELL` are only warned about.
- `PFACTORY_WORKSPACE_ROOT=/home/nonroot/.pfactory`, and
  `PROJECT_WORKSPACE_ROOT` and `PFACTORY_WORKSPACES_DIR`, both
  `/home/nonroot/.pfactory/workspaces`, are fixed there too. They equal the
  defaults under that `HOME`, so no install changes, and a host path left in
  `.env` cannot move workspaces off the volume.
- Compose passes `KEY=   # text` on as the value `# text`, so `.env.example`
  has no comment after an empty value, commented-out lines included.
- Keep the `./data` bind mount. No new service. `app.command` prints the one
  `chown` command and exits 1 when the folder is not writable, else `exec`s the
  Dockerfile `CMD`. Only the user re-owns files.
- The printed command mounts `${PFACTORY_DATA_DIR:-./data}`, inside a quoted
  heredoc, and says to add `sudo` if the stack was started with `sudo`. Compose does not expand `~`
  inside the text, so the message and the guide say to write it out.
- Upgrade is `docker compose up -d --build`: `up -d` alone reuses the old
  `pfactory:local` image with the new `.env` pass-through.
- `data/` stays out of the image build context and out of git.
- A comma-separated `APP_CORS_ORIGINS` must work: `NoDecode` on the field,
  `pydantic-settings>=2.7.0`.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 `.env` reaches the app, and is optional | `tests/test_compose_file.py`; `docker compose config --quiet` with and without `.env` | pre-merge |
| O2 a clear stop on an unwritable data folder | the test runs the script and compares the command with `ContainerAPP.md` | pre-merge |
| O3 no file is re-owned without the user | the test: only `app`, no `chown` outside the printed text | pre-merge |
| O4 both CORS forms load | `test_cors_origins_from_env_take_both_documented_forms` | pre-merge |
| O5 a real start with Docker and Podman | Post-merge 1 to 3 | post-merge |

## Steps

1. `docker-compose.yml`, `tests/test_compose_file.py` (new), `.dockerignore`,
   `.gitignore`: add the test first and see it fail. No container runs: the test
   reads the compose file as YAML and runs the `command` script on the host with
   `sh`, the data path swapped and the `exec` line replaced by an `echo`. It
   checks:
   - `env_file` is `.env` with `required: false`;
   - `environment` holds `HOME`, `APP_HOST`, `APP_PORT=3114`, `APP_DEBUG=false`,
     `APP_PROJECTS_DATA_DIR`, `APP_BACKEND_PATH` and the three workspace roots;
   - no line of `.env.example` has a comment after an empty value
     (`^#? ?[A-Z0-9_]+=[ \t]*#`);
   - `data/` is in `.dockerignore` and `/data/` in `.gitignore`;
   - on a writable folder the script starts the app at once;
   - on an unwritable folder (skipped as root) it exits 1, does not start, and
     its last line is the `docker run --rm --user 0` command, mounting `./data`
     with `-R 65532:65532 /d`, also a line of `ContainerAPP.md`;
   - that command mounts the same `${PFACTORY_DATA_DIR:-./data}` as the volume;
   - `app` is the only service and `chown` appears only inside the heredoc;
   - the `exec` line equals the Dockerfile's last `CMD`;
   - no `$` in the script is left for compose to expand.

   On `app`
   (lines 26 to 35) add `env_file`, the eight `environment` entries and, after
   `user`, the `command` script; update the header comments (lines 7 to 9).
   Add `data/` under `.dockerignore` "Runtime/sensitive data" and `/data/` to
   `.gitignore` after `!.env.example`.

   ```yaml
   command:
     - sh
     - -c
     - |
       d=/home/nonroot/.pfactory
       if ! [ -w "$$d" ]; then
         # quoted heredoc: compose fills the path in, the shell prints it as is
         cat <<'EOF'
       PFactory cannot start: the data folder is not writable by uid 65532.
       Run this once next to docker-compose.yml (podman run with Podman; add sudo if you started the stack with sudo; write out a leading ~ in full):
       docker run --rm --user 0 -v "${PFACTORY_DATA_DIR:-./data}:/d" --entrypoint chown pfactory:local -R 65532:65532 /d
       EOF
         exit 1
       fi
       exec /home/projects/MagesticAI/.venv/bin/python -m server.main
   ```

   → verify by `pytest tests/test_compose_file.py`: only the `.env.example`
   and unwritable-folder tests fail, as step 3 writes what they read; and
   `docker compose config --quiet`.
   Deps: none
   Traps: the exec line must equal the Dockerfile's last `CMD`; `$$` is a literal
   `$`, only the data folder path uses one `$`; `docker compose config` with a
   real `.env` prints its values, so use `--quiet`; run no container.
   Skills: none
2. `apps/web-server/server/config.py` (`CORS_ORIGINS`, about lines 68 to 85):
   `CORS_ORIGINS: Annotated[list[str], NoDecode]`; in `_parse_cors_origins` the
   `[` branch returns `json.loads(stripped)`; import `json`, `Annotated` and
   `NoDecode`. `apps/web-server/requirements.txt`: `pydantic-settings>=2.7.0`.
   Add to the test file, for `"https://a:1,http://b:2"` and the JSON list of the
   same two: load `Settings().CORS_ORIGINS` in a child process with
   `APP_CORS_ORIGINS` set and `HOME` and the working folder at `tmp_path`.
   → verify by `pytest tests/test_compose_file.py`: the new cases pass, only
   step 1's two expected failures remain; in `apps/web-server`,
   `pytest tests/test_email_oauth_target_origin.py`.
   Deps: 1
   Traps: importing `server.config` writes the token and JWT secret files under
   `HOME`, hence the child process.
   Skills: none
3. Documentation.
   - `.env.example`: move each comment after an empty value to the line above
     it. The header says every value is passed in; single-quote a value
     with `$`; do not set `PATH` or `PYTHONPATH`; paths are read in the container; the fixed
     variables, the three workspace roots included; compose does not read `apps/*/.env`; data outside the volume is
     lost on recreate. The CORS comment says the
     value replaces the localhost defaults.
   - `ContainerAPP.md`: token from `APP_API_TOKEN` if set; a "Data folder"
     section with the same `chown` command as the script; fix base image, user,
     venv, data folder and `down -v`; the `.env` upgrade warnings (also triager
     write flags, metered API keys, host paths); upgrade with `up -d --build`;
     images built earlier may contain `./data`; write out a leading `~`; drop
     `APP_HOST`, `APP_PORT`, `APP_DEBUG` from "Key vars".
     Under "Environment Variables" also name the fixed variables, say Docker
     Compose 2.24.0+ or `podman-compose` 1.2.0+ is needed, and warn not to set
     `PATH` or `PYTHONPATH` and to keep `APP_DEFAULT_SHELL` to a shell in the
     image.
   - `guides/shipping.md` section 2: `.env` reaches the app, the one `chown`,
     link to `ContainerAPP.md#data-folder`; upgrade with `up -d --build`.
   - `docs/dev/environment-reference.md`: `APP_CORS_ORIGINS` replaces the
     localhost defaults.
   - `CHANGELOG.md`, `Unreleased`, `Bug Fixes`: one entry, with `--build` and the
     old-image note.
   → verify by `pytest tests/test_compose_file.py` (all pass) and by reading
     against `server/config.py`, `server/main.py`,
   `server/crypto/kms/__init__.py`, `Dockerfile` and `docker-compose.yml`.
   Deps: 1, 2
   Traps: no secret value in any file.
   Skills: none

## Post-merge

1. Fresh clone on Linux, no `data/`, `.env` with only `APP_MAX_TERMINALS=7`:
   `docker compose up -d --build`. The log shows the message. Run the printed
   command; the app starts by itself, `curl -fsS http://localhost:3114/api/health`
   succeeds and `docker compose exec app printenv APP_MAX_TERMINALS` prints `7`.
2. The same with `podman-compose` (rootless).
3. Upgrade of an existing install: start the old file with data in use, note the
   owner, update and `up -d --build`. Owner unchanged, old token works, projects
   still listed.

## Tests

Expected; the results go in `## Evidence`.

- `pytest tests/test_compose_file.py`: all 11 pass. On the old code only the
  JSON CORS form passes.
- Root test files that name compose, `.env.example`, `.dockerignore`,
  `.gitignore`, `server.config`, `ContainerAPP.md` or `shipping.md`, and the
  `apps/web-server/tests` files that read settings: no failure.
- `docker compose config --quiet`: exit 0, with and without `.env`.

## Rollback

Revert the commit. No data step: a folder owned by uid 65532 stays right for the
old file. `.env` values stop reaching the app, so a token set by `APP_API_TOKEN`
falls back to `.token`. Credentials saved while `KMS_FERNET_KEY` came from `.env`
cannot be read until that key is set another way, or they are entered again.

## Deviations

## Evidence

## Review triage

Three draft reviewers (design, operations, proof), all checked and accepted:

- The printed command does not expand a leading `~`: message and guide say so.
- A host path in an old `.env` can put data outside the volume: documented.
- `up -d` without `--build` runs the old image with the new `.env`: documented.
- Earlier local images may contain `./data`: documented.
- Triager write flags and metered API keys in `.env` now apply: documented.

- agy-plan r1: 3 findings
- agy-plan r1 F1 draft plan states pass counts as if already run => fixed (plan/2026-12-25-1284-compose-env-data.md, '## Tests' now lists expected results)
- agy-plan r1 F2 step 3 omits the APP_DEFAULT_SHELL warning and the compose version floor => fixed (plan/2026-12-25-1284-compose-env-data.md step 3; ContainerAPP.md in the tried fix already had both)
- agy-plan r1 F3 step 1 points at another repo's test instead of listing the cases => fixed (plan/2026-12-25-1284-compose-env-data.md step 1 lists every check)
