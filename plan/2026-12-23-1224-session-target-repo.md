---
status: draft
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

`GET /api/plan/sessions` rows and completion events get `repo`. CFactory decides from it who may
see a work item, so it is set only when the repository matched a configured project at intake,
else null. `emit_repo` is never used. A project record with `source: plan-session` was made from
typed input and does not count. An issue intake alone does not count either: the `from-issue`
caller types `repo` and nothing checks it (see the spec; this narrows the manager's first rule).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 row and event carry a known repository | step 1 tests | pre-merge |
| O2 null without a configured project | step 1 tests | pre-merge |
| O1 on the live portal | a list row of a known repository shows `repo` | post-merge |

## Steps

1. Code and tests. Add the tests first and see them fail.
   - `tests/test_plan_session_org_scope.py`: import `build_completion_event` from
     `plan.completion`; at the end add, using the existing `env` fixture, row and event tests for:
     a configured repo through `ingest-text`, file upload, `from-issue` (stages off and on, with
     `auto_start_stage: false` so no network) and MCP `ingest-approved`; `acme/typed` gives null,
     with no record, with a `plan-session` record and through `from-issue`; a `plan-session`
     record listed before the configured one does not hide it; a parametrized `ingest_text`
     table of shapes (issue number alone, gitlab forms, a repeated prefix, `.git`, extra
     slashes, an empty segment, URL, SSH form, no repo).
   - `apps/web-server/server/routes/project_authz.py`: add `configured: bool = False` to
     `ProjectAccess`. In `require_repo_project_role`, where a visible match is authorized,
     return `replace(access, configured=...)`: true when any visible match has a `source` other
     than `plan-session`. Which project is authorized does not change. The intake fallback
     keeps false.
   - `apps/web-server/server/routes/plan_pipeline.py`: `_ingest_org` sets
     `request.state.repo_configured = getattr(access, "configured", False)`; `ingest-text` and `ingest_upload` pass
     `repo_configured=getattr(request.state, "repo_configured", False)`. `from-issue` sets
     `configured = getattr(repo_access, "configured", False)` and passes it as
     `repo_configured` to its two `ingest_text` calls and to
     `ingest_from_issue`.
   - `apps/web-server/server/mcp_stdio/router.py`: `proxy_plan_ingest_approved` passes
     `repo_configured=getattr(access, "configured", False)`. The default keeps the existing
     tests' fake access objects working, so no other test file changes.
   - `apps/backend/plan/service.py`: import `parse_repo_ref, qualify_repo` from
     `plan.repo_ref`. Add `repo_configured: bool = False` to `PlanSession`, and as an argument to
     `ingest_text`, `ingest_bytes` and `ingest_approved`, set beside `session.repo`.
     `ingest_from_issue` passes `bool(kwargs.get("repo_configured"))` on. Add `"repo":
     self.target_repo` to `summary()` and add before it:

     ```python
     @property
     def target_repo(self) -> str | None:
         if not self.repo_configured:
             return None
         ref = parse_repo_ref(qualify_repo(self.provider, self.repo))
         if ref is None:
             return None
         provider, path = ref
         path = path.rstrip("/").removesuffix(".git").strip("/")
         parts = path.split("/")
         if ":" in path or "@" in path or len(parts) < 2 or not all(parts):  # noqa: PLR2004
             return None
         return qualify_repo(provider, path)
     ```

     with a docstring naming #1224 and why it never guesses.
   - `apps/backend/plan/completion.py`: add `"repo": session.target_repo` to the event.
   Verify: `pytest tests/test_plan_session_org_scope.py tests/test_plan_completion.py`.
   Deps: none
   Traps: #1245 and #1246 also edit `service.py`; rebase, do not reformat. Run tests with a
   temporary `HOME`. Never point a test at a real database.
   Skills: none
2. Documentation: `docs/architecture.md` (Completion event bullet: the `repo` field and its
   rule), `openapi.yaml` (`components.schemas.PlanSession.repo`, nullable string),
   `CHANGELOG.md` (Unreleased, Bug Fixes). Verify: `python3 scripts/validate-catalog.py`.
   Deps: 1
   Traps: none
   Skills: none

## Post-merge

1. After the deploy, read `GET /api/plan/sessions` and count rows with a non-null `repo`. If
   known repositories show null, check that each has a project other than a `plan-session` record.

## Tests

`pytest tests/test_plan_*.py tests/test_tenant_scoping.py tests/test_issue_stage_machine.py
tests/test_task_route_rbac.py tests/test_agent_api.py tests/test_mcp_stdio_proxy.py` passes.
`ruff check` shows no new kind of finding on the changed files (the argument counts of
`ingest_text` and `ingest_bytes` grow by one). CI also runs `scripts/ratchet_lint.py`,
`scripts/mypy_strict_packages.py` and the whole suite with `DATABASE_URL`; these are relied on
in CI and not run locally.

## Rollback

Revert the commit. Old code ignores the stored `repo_configured` field.

## Deviations

## Evidence

## Review triage
