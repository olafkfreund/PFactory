---
status: approved
issue: 1190
spec: spec/2026-12-12-1190-private-repo-clone-token.md
coders:
  1: agy # owner rule (2026-12-10): Codex and agy implement, Claude manages
tiers:
  1: "heavy — routes a secret (the pod GitHub token) to git"
reviewers:
  - codex (plan) # agent-team: default plan reviewer; the step is heavy
  - codex (diff) # a provider other than the implementer (agy)
files:
  - apps/web-server/server/routes/projects.py
  - apps/web-server/server/services/project_workspace_service.py
  - apps/web-server/server/services/auto_fix_service.py
  - tests/test_git_credentials.py
  - tests/test_project_clone_pod_token.py
  - plan/2026-12-12-1190-private-repo-clone-token.md
dependencies: []
---

# Plan: onboard a private GitHub repo without a stored credential

PFactory, branch `fix/1190-private-repo-clone-token` off `dev`. The PR says `Closes #1190` and `Refs olafkfreund/Factory#3890`.

## Decisions carried from the spec

All in `apps/web-server/server/services/project_workspace_service.py` unless named.

- New public `pod_github_credential(git_url: str) -> tuple[str, str] | None`: `None` unless `re.fullmatch(r"https://(?i:github\.com)/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/?", git_url)`. Then `token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")`; return `("x-access-token", token) if token else None`. Docstring names Factory#3890.
- `_git_askpass_env(username, token, *, host: str | None = None)`. When `host` is given, export `GIT_PASS_PROMPT=f"Password for 'https://{username}@{host}'"`. The askpass script becomes:
  ```sh
  #!/bin/sh
  case "$1" in
    Username*) printf '%s' "$GIT_USER" ;;
    *) if [ -z "$GIT_PASS_PROMPT" ]; then printf '%s' "$GIT_PASS"; else case "$1" in "$GIT_PASS_PROMPT"*) printf '%s' "$GIT_PASS" ;; *) exit 1 ;; esac; fi ;;
  esac
  ```
  (the quoted `"$GIT_PASS_PROMPT"` in a `case` pattern matches literally, so prompt text with glob characters is safe). Both forms also export `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=credential.helper`, `GIT_CONFIG_VALUE_0=""`.
- `clone_or_update`: pass `host=urllib.parse.urlsplit(git_url).hostname` to `_git_askpass_env`. Other callers of `_git_askpass_env` (TFactory `routes/specs.py`, if any) are left unchanged and keep the unbound behaviour.
- `apps/web-server/server/routes/projects.py` clone mode (about line 668): after `if project.gitCredentialId: ...` add `else: credential = pod_github_credential(project.gitUrl)` (import it next to `clone_or_update` wherever that import lives in this file).
- `apps/web-server/server/services/auto_fix_service.py` `_pull_clone_if_any`: pass `credential=pod_github_credential(git_url)` to `clone_or_update`.
- Exposure: no argv, URL, `.git/config` or log line carries the token; it is in `GIT_PASS` in the git child's environment, as for stored credentials today.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A github.com HTTPS clone with no credential id uses the pod token | test_create_project_uses_pod_token (GITHUB_TOKEN and GH_TOKEN) | pre-merge |
| O2 Token offered only for the exact URL form, only to that host's password prompt, never to a credential helper; a stored credential wins | test_pod_credential_url_table, test_askpass_answers_only_the_bound_host, test_askpass_env_disables_credential_helpers, test_stored_credential_wins | pre-merge |
| O3 Auto-Fix refresh uses the same credential | test_pull_clone_uses_pod_token | pre-merge |

## Steps

1. Apply the decisions. New `tests/test_project_clone_pod_token.py`:
   - `test_pod_credential_url_table`: with `GITHUB_TOKEN=tok`, `https://github.com/o/r`, `https://github.com/o/r.git`, `https://GitHub.com/o/r/` give `("x-access-token", "tok")`; `None` for `http://github.com/o/r`, `https://gitlab.com/o/r`, `https://github.com.evil.test/o/r`, `https://github.com:443/o/r`, `https://github.com:/o/r`, `https://u@github.com/o/r`, `https://github.com/o/r?x=1`, `https://github.com/o/r#f`, `https://github.com/o/r/extra`, `git@github.com:o/r.git`; and `None` for a valid URL when neither env var is set (`monkeypatch.delenv(..., raising=False)`).
   - `test_create_project_uses_pod_token`: parametrised over `GITHUB_TOKEN` and `GH_TOKEN` (delete the other). Monkeypatch `load_projects`/`save_projects` on `server.routes.projects` as `test_add_project_persists_cloned_from` in `tests/test_auto_fix_pull_on_poll.py` does, and patch `clone_or_update` at `server.routes.projects.clone_or_update` (where the route actually looks it up) with an async fake that records kwargs and returns a `tmp_path` dir. `await create_project(ProjectCreate(gitUrl="https://github.com/o/r.git"))`; assert the fake got `credential == ("x-access-token", "tok")`.
   - `test_stored_credential_wins`: same, with `gitCredentialId="c1"` and `_resolve_git_credential` monkeypatched on `server.routes.projects` to an async fake returning `("user", "stored")`; the fake clone got `("user", "stored")`.
   - `test_askpass_answers_only_the_bound_host`: enter `_git_askpass_env("x-access-token", "tok", host="github.com")`, run the script with `subprocess.run([env["GIT_ASKPASS"], prompt], env={**os.environ, **env}, capture_output=True, text=True)`: `"Password for 'https://x-access-token@github.com': "` prints `tok`; `"Password for 'https://x-access-token@evil.test': "` prints nothing and exits 1; `"Username for 'https://github.com': "` prints `x-access-token`. Without `host`, the evil prompt still prints `tok` (unbound behaviour kept).
   - `test_askpass_env_disables_credential_helpers`: the env has `GIT_CONFIG_COUNT == "1"`, `GIT_CONFIG_KEY_0 == "credential.helper"`, `GIT_CONFIG_VALUE_0 == ""`.
   - `test_pull_clone_uses_pod_token`: follow the existing `_pull_clone_if_any` tests in `tests/test_auto_fix_pull_on_poll.py` (they patch `server.services.project_workspace_service.clone_or_update`); a github.com `clonedFrom` gets `credential == ("x-access-token", "tok")`, a gitlab one gets `None`.
   Update `tests/test_git_credentials.py` only where it asserts the exact askpass env or script and the new keys break it.
   → verify by:
   ```bash
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/pytest tests/test_project_clone_pod_token.py tests/test_auto_fix_pull_on_poll.py tests/test_git_credentials.py -q
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/pytest tests/ apps/web-server/tests/ -q -k "clone or credential or askpass or project" -m "not slow"
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff check apps/web-server/server/routes/projects.py apps/web-server/server/services/project_workspace_service.py apps/web-server/server/services/auto_fix_service.py tests/test_project_clone_pod_token.py
   /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin/ruff format --check apps/web-server/server/routes/projects.py apps/web-server/server/services/project_workspace_service.py apps/web-server/server/services/auto_fix_service.py tests/test_project_clone_pod_token.py
   ```
   Run from the worktree root, as CI does. Red run: `test_create_project_uses_pod_token` fails before the change (credential is `None`).
   Deps: none
   Traps:
   - The worktree has no venv; use the main checkout's.
   - Never print or log the token; tests use the dummy `tok`.
   - Ruff findings matter only on changed lines (a diff-scoped ratchet gates CI).
   - The local pre-commit hook may fail on a stale mcp in the venv; the manager commits with `--no-verify`.
   - Never stage, commit or push; the manager does.

## Post-merge

1. After the next PFactory deploy: `factory project add pfactory <a private olafkfreund repo>` clones (owner check, Factory#3890).

## Tests

The commands under step 1, all green.

## Rollback

Revert the merge commit.

## Deviations

- Step 1 (agy): the askpass `if` branch is split over several lines to stay within the 100-column limit; same POSIX semantics.
- Step 1 (manager): the host match uses `(?ai:github\.com)` (ASCII-only case folding) with a `gıthub.com` regression case. `(?i:...)` folds the dotless i under Unicode rules and accepted that distinct host, which the TFactory implementation (#1777) caught. Checked: `re.fullmatch(r'https://(?i:github\.com)/o/r', 'https://gıthub.com/o/r')` → True; with `(?ai:` → False.

- Step 1 (manager, after the diff reviews): the askpass password is bound only for a github.com repository URL (`_bound_prompt_host`), with the host spelled as the URL writes it and only for a username git does not percent-encode; other URLs keep the unbound answer. The spec said `host=urlsplit(git_url).hostname` binds stored credentials too, but git's prompt keeps the URL's case, port and scheme, so that broke stored credentials on ports, `http://`, mixed-case hosts and encoded usernames, and pod-token clones of `https://GitHub.com/...` (found on TFactory#1777 and here). The match is now exact (`"$GIT_PASS_PROMPT: "`), and the helper reset goes into `GIT_CONFIG_PARAMETERS` (`_no_credential_helper_env`): `'credential.helper=' 'credential.useHttpPath=false'` appended after any inherited parameters. Git reads those last, so an inherited helper cannot come back, inherited settings are kept, and `useHttpPath=false` keeps the repository path out of the prompt the binding matches. This replaces the plan's `GIT_CONFIG_COUNT=1` entries.

## Evidence

- 1: `pytest tests/test_project_clone_pod_token.py tests/test_auto_fix_pull_on_poll.py tests/test_git_credentials.py -q` → 19 passed; `ruff format --check` → clean; `ruff check` → no finding on changed lines
- 1 red: `pytest tests/test_project_clone_pod_token.py -k test_create_project_uses_pod_token -q` (before the change) → 2 failed: AssertionError: assert None == ('x-access-token', 'tok')
- O1: `pytest tests/test_project_clone_pod_token.py -q -k uses_pod_token` → passed
- O2: `pytest tests/test_project_clone_pod_token.py -q -k "url_table or askpass or stored_credential or bound_prompt or credential_helper"` → passed
- O3: `pytest tests/test_project_clone_pod_token.py -q -k pull_clone` → passed

## Review triage

- codex-diff r1: 5 findings
- codex-diff r1 F1 [blocker] an inherited GIT_CONFIG_PARAMETERS helper is read after GIT_CONFIG_* and comes back => fixed (reset appended to GIT_CONFIG_PARAMETERS; test reads git's effective config)
- codex-diff r1 F2 GIT_CONFIG_COUNT=1 discarded inherited indexed settings => fixed (GIT_CONFIG_* untouched; parameters appended)
- codex-diff r1 F3 urlsplit().hostname lowercases and drops the port, so git's prompt did not match => fixed (bind only github.com, host as written)
- codex-diff r1 F4 credential.useHttpPath=true adds the path to the prompt => fixed (pinned to false in the same parameters)
- codex-diff r1 F5 Auto-Fix refresh ignores a stored gitCredentialId => rejected: unchanged from before (it passed no credential); out of this plan's scope

- codex-plan r1: 5 findings
- codex-plan r1 F1 [blocker] the URL check does not bind the password to git's effective destination (redirect, rewrite, other remote) => fixed (spec/plan: askpass answers only the bound host's prompt)
- codex-plan r1 F2 a configured credential helper could see or store the pod token => fixed (spec/plan: empty credential.helper via GIT_CONFIG_*)
- codex-plan r1 F3 the URL predicate accepted more than owner/repo (empty port, query, fragment, extra path) => fixed (spec/plan: full-URL regex and negative table)
- codex-plan r1 F4 the spec misdescribed the exposure (token is in GIT_PASS env, not a 0600 file) and failure logs => fixed (spec exposure model corrected; git never prints a password, and the bound askpass refuses other prompts, so no network test is added)
- codex-plan r1 F5 Auto-Fix refresh would clone without the credential and go stale => fixed (intent O3, plan)
- codex-diff r2: 3 findings
- codex-diff r2 F1 Auto-Fix refresh overrides a helper-based credential path for a project registered with a stored credential => rejected: the plan's decision (Auto-Fix refresh uses the pod token for github.com URLs). Before the change refresh passed no credential, and the pod image configures no git helper, so a helper-based refresh path does not exist today. Persisting the credential source is a schema change outside this plan.
- codex-diff r2 F2 an inherited GIT_PASS_PROMPT binds an unbound credential => fixed (GIT_PASS_PROMPT always set, empty when unbound; test_unbound_credential_ignores_an_inherited_binding)
- codex-diff r2 F3 the negative case does not exercise the exact ': ' match => fixed (suffixed-prompt case in test_askpass_matches_the_exact_prompt)

- codex-diff r3: 0 findings (no explicit verdict line; F2 and F3 confirmed fixed, and the F1 rejection confirmed against the Dockerfiles and the Helm and GitOps manifests)
