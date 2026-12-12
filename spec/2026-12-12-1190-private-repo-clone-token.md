---
status: approved
issue: 1190
intent: intent/2026-12-12-1190-private-repo-clone-token.md
---

# Spec: onboard a private GitHub repo without a stored credential

## Design

All in `apps/web-server/server/services/project_workspace_service.py` unless named.

1. **Which URLs get the pod token.** New `pod_github_credential(git_url) -> tuple[str, str] | None`. It returns `None` unless the whole URL matches `https://github.com/<owner>/<repo>` with an optional `.git` and optional trailing slash: `re.fullmatch(r"https://(?i:github\.com)/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/?", git_url)` (no userinfo, port, empty port, query, fragment or extra path segment). Then `token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")`; it returns `("x-access-token", token)` if set.
2. **Bind the password to the destination.** `_git_askpass_env(username, token, *, host=None)` exports `GIT_PASS_PROMPT=f"Password for 'https://{username}@{host}'"` when `host` is given. The askpass script answers a password only to a prompt that starts with `$GIT_PASS_PROMPT`, and exits 1 for any other password prompt. Git builds that prompt from the host it is actually talking to, so after a redirect, a URL rewrite or a pull from another remote, the prompt names another host and no password is given. Without `host` (TFactory's `routes/specs.py` caller, if present) the old answer-anything behaviour stays. `clone_or_update` passes `host=urlsplit(git_url).hostname`, which binds stored credentials too.
3. **No credential helper.** The same env adds `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=credential.helper`, `GIT_CONFIG_VALUE_0=` (empty). An empty `credential.helper` resets the helper list, so no helper is asked first or stores the credential afterwards.
4. **Route.** In `apps/web-server/server/routes/projects.py` (clone mode, about line 668): `gitCredentialId` first; otherwise `credential = pod_github_credential(project.gitUrl)`.
5. **Refresh.** In `apps/web-server/server/services/auto_fix_service.py` `_pull_clone_if_any`, pass `credential=pod_github_credential(git_url)` to `clone_or_update`.

Exposure model: the token is in no argv, no URL, no `.git/config` and no log line. Git does not print a password in its stderr, and the askpass refuses mismatched prompts. It sits in `GIT_PASS` in the git child's environment, as stored credentials do today.

## Alternatives rejected

- Porting AIFactory's GitHub App org-token service: production runs without the per-org installation map, so it would mint nothing more than the PAT; revisit when a second org needs isolation.
- `--git-credential-id` on the CLI only: needs a stored PAT per portal and does not fix the portal or MCP path.

## Risks

- Any signed-in user who can register a project can clone a private repo the pod token can read, as in AIFactory today. Registration already requires the project-create permission and the repo-claim checks.
- The askpass binding also applies to stored credentials: a stored credential no longer answers a prompt for a host other than the clone URL's host. That is the intended hardening.
- Git's prompt text (`Password for '<scheme>://<user>@<host>': `) has been stable for years. A test runs the real script with the exact prompt so a change is caught.
- An unset token keeps today's behaviour (public repos clone, private ones fail with the same error).

## Verification

- O1: route test with `gitUrl="https://github.com/o/r.git"`, no credential id and `GITHUB_TOKEN` set: the fake `clone_or_update` receives `("x-access-token", token)`; the same with only `GH_TOKEN`.
- O2: a table test of `pod_github_credential` (accepted forms and `None` for http, other hosts, `github.com.evil.test`, ports, empty port, userinfo, query, fragment, extra path, ssh, no token). A test runs the real askpass script with the `_git_askpass_env` environment: the matching prompt gets the token; `Password for 'https://x-access-token@evil.test': ` gets nothing and exit 1; `Username for ...` gets the user. The env holds `GIT_CONFIG_KEY_0=credential.helper` with an empty value. A stored-credential test shows `gitCredentialId` wins.
- O3: an Auto-Fix test shows `_pull_clone_if_any` passes `("x-access-token", token)` for a github.com `clonedFrom`, and `None` for another host.
