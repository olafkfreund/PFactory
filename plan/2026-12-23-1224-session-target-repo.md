---
status: approved
issue: 1224
spec: spec/2026-12-23-1224-session-target-repo.md
tiers:
  1: "heavy — security: the value decides who may see a work item in CFactory"
  2: "light — documentation"
reviewers:
  - agy (plan)  # check the trust rule for a way typed input becomes a reported repository
  - agy (diff)  # a provider other than the implementer
files:
  - intent/2026-12-23-1224-session-target-repo.md
  - spec/2026-12-23-1224-session-target-repo.md
  - plan/2026-12-23-1224-session-target-repo.md
  - apps/backend/plan/service.py
  - apps/backend/plan/completion.py
  - apps/web-server/server/routes/plan_pipeline.py
  - apps/web-server/server/routes/project_authz.py
  - apps/web-server/server/mcp_stdio/router.py
  - tests/test_plan_session_org_scope.py
  - docs/architecture.md
  - openapi.yaml
  - CHANGELOG.md
dependencies: []
---

# Plan: report the target repository on plan session rows and completion events (#1224)

All decisions: decided by the manager on the owner's pre-approval of 2026-12-23.

`GET /api/plan/sessions` rows and completion events get `repo`. CFactory decides from it who
may see a work item. So the value is set only when the repository matched a configured project
at intake. Else it is null. `emit_repo` is never used.

The rules:

1. A project record is configured when its `source` is not `plan-session`. A `plan-session`
   record was made from typed input.
2. The record must be in the same organisation as the project the caller was authorised for.
   The role was checked there. A record the caller can only view elsewhere never counts.
3. An issue intake without a configured project reports null. The `from-issue` caller types
   `repo` and nothing checks it. Confirmed.
4. A qualified repository (`gitlab:g/p`) of a configured project is reported qualified once, on
   every intake path. A repeated or mismatched prefix gives null.
5. The flag is always set explicitly. It is false when there is no repository.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 row and event carry a known repository | step 1 tests | pre-merge |
| O2 null without a configured project | step 1 tests | pre-merge |
| O1 on the live portal | a list row of a known repository shows `repo` | post-merge |

## Steps

1. Code and tests. Add the tests first and see them fail.
   - `tests/test_plan_session_org_scope.py`: import `build_completion_event` from
     `plan.completion`. At the end add 37 test cases with the `env` fixture:
     - a configured repo through `ingest-text` (row and event) and file upload;
     - `from-issue`, for `acme/a` and `acme/typed`, with stages off, stages on, and stages on
       with `service.ingest_from_issue` set to None (the third call site). Send
       `auto_start_stage: false`, so there is no network;
     - MCP `ingest-approved` with (`github`, `acme/a`), (`gitlab`, `g/p`), (`gitlab`,
       `gitlab:g/p`), and (`github`, `gitlab:g/p`) which is null. Add a gitlab project record;
     - `gitlab:g/p` through `ingest-text`, file upload and `from-issue`;
     - `acme/typed` is null with no record and with a `plan-session` record;
     - a `plan-session` record listed first does not hide the configured one;
     - `writer-a` is `member` in A (`plan-session` record) and `viewer` in B (configured
       record): null;
     - `_ingest_org` without a repo sets `request.state.repo_configured` to False;
     - a parametrized `ingest_text` table: issue number alone, gitlab forms, repeated and
       mismatched prefixes, `.git`, extra slashes, an empty segment, URL, SSH form, one segment, an `@`, no repo.
   - `apps/web-server/server/routes/project_authz.py`: add `configured: bool = False` to
     `ProjectAccess`. In `require_repo_project_role`, where a visible match is authorised:

     ```python
     org = projects[pid].get("org_id")
     configured = any(
         projects[p].get("org_id") == org and projects[p].get("source") != "plan-session"
         for p in matches
     )
     return replace(access, configured=configured)
     ```

     Which project is authorised does not change. The intake fallback keeps false.
   - `apps/web-server/server/routes/plan_pipeline.py`: `_ingest_org` starts with `access =
     None`, and after the `if repo:` lookup always sets `request.state.repo_configured =
     getattr(access, "configured", False)`. Its return type stays, because other tests replace
     it. `ingest-text` and `ingest_upload` pass `repo_configured=getattr(request.state,
     "repo_configured", False)`. `from-issue` sets `configured = getattr(repo_access,
     "configured", False)` and passes it to both `ingest_text` calls and to
     `ingest_from_issue`.
   - `apps/web-server/server/mcp_stdio/router.py`: `proxy_plan_ingest_approved` passes
     `repo_configured=getattr(access, "configured", False)`. The default keeps the fake access
     objects of existing tests working.
   - `apps/backend/plan/service.py`: import `GITHUB, parse_repo_ref, provider_of,
     qualify_repo` from `plan.repo_ref`. Add `repo_configured: bool = False` to `PlanSession`,
     and as an argument to `ingest_text`, `ingest_bytes` and `ingest_approved`, set beside
     `session.repo`. In `ingest_approved` set it to `repo_configured and (provider != GITHUB
     or provider_of(repo) == GITHUB)`: there `provider` is the caller's claim.
     `ingest_from_issue` passes `bool(kwargs.get("repo_configured"))` on. Add `"repo":
     self.target_repo` to `summary()`, and this property before it, with a docstring that
     names #1224 and says why it never guesses:

     ```python
     @property
     def target_repo(self) -> str | None:
         if not self.repo_configured:
             return None
         value = (self.repo or "").strip()
         head, sep, tail = value.partition(":")
         if sep and head.lower() == self.provider != GITHUB:
             value = tail  # ingest-approved keeps the caller's text: qualify once, not twice
         ref = parse_repo_ref(qualify_repo(self.provider, value))
         if ref is None:
             return None
         provider, path = ref
         path = path.rstrip("/").removesuffix(".git").strip("/")
         parts = path.split("/")
         if ":" in path or "@" in path or len(parts) < 2 or not all(parts):  # noqa: PLR2004
             return None
         return qualify_repo(provider, path)
     ```
   - `apps/backend/plan/completion.py`: add `"repo": session.target_repo` to the event.

   red: `pytest tests/test_plan_session_org_scope.py` with the new tests and the old code: 37
   fail, 17 pass.
   Verify: `pytest tests/test_plan_session_org_scope.py tests/test_plan_completion.py` passes.
   Deps: none
   Traps: #1246 also changes `service.py`. Keep the edits small and do not reformat. Run tests
   with a temporary `HOME`. Never point a test at a real database.
   Skills: none
2. Documentation: `docs/architecture.md` (Completion event bullet: the `repo` field and its
   rule), `openapi.yaml` (`components.schemas.PlanSession.repo`, nullable string),
   `CHANGELOG.md` (Unreleased, Bug Fixes). Verify: `python3 scripts/validate-catalog.py`.
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

1. After the deploy, read `GET /api/plan/sessions` and count rows with a non-null `repo`. If a
   known repository shows null, check that its organisation has a project record for it other
   than a `plan-session` record.

## Tests

`pytest tests/test_plan_*.py tests/test_tenant_scoping.py tests/test_issue_stage_machine.py
tests/test_task_route_rbac.py tests/test_agent_api.py tests/test_mcp_stdio_proxy.py
tests/test_ingest_approved.py` passes. `ruff check` findings on the changed files are the same
in kind and number as on `dev`. `mypy --strict` counts do not rise. CI also runs
`scripts/ratchet_lint.py`, `scripts/mypy_strict_packages.py` and the whole suite with
`DATABASE_URL`. These are not run locally.

## Rollback

Revert the commit. Old code ignores the stored `repo_configured` field.

## Deviations

## Evidence

- 1 red: `pytest tests/test_plan_session_org_scope.py` on the old code → 37 failed, 17 passed
- 1: `pytest` on that file, completion, tenant scoping, route roles and the MCP proxy → 173 passed
- 1: approved ingest, agent API and issue stage tests → 66 passed; 22 more files that touch these routes → 567 passed
- 1: `scripts/ratchet_lint.py` (ruff and `mypy --strict`) → PASSED, no new violation
- 2: `python3 scripts/validate-catalog.py` → 5 entities, openapi.yaml and mkdocs.yml valid, exit 0
- 2: docs/architecture.md
- 2: openapi.yaml
- 2: CHANGELOG.md
- O1: `pytest tests/test_plan_session_org_scope.py` → passed
- O2: the null cases in that file → passed

## Review triage

- agy-plan r1: 3 findings
- agy-plan r1 F1 [blocker] a viewer in another organisation makes a repository configured => fixed (9c6eb6ac05)
- agy-plan r1 F2 a qualified repository from ingest-approved is qualified twice => fixed (9c6eb6ac05)
- agy-plan r1 F3 the flag is hidden state and is not always set => fixed (9c6eb6ac05)
- agy-diff r1: 2 findings
- agy-diff r1 F1 the catalogue check has no recorded run => fixed (docs/architecture.md)
- agy-diff r1 F2 no recorded run of strict mypy => fixed (scripts/ratchet_lint.py)
