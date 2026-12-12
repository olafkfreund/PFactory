---
status: approved
issue: 1205
spec: spec/2026-12-12-1205-disabled-source-findings.md
tiers:
  1: "light — a few lines in one function plus one test, checked by that test and the existing source-filter tests"
reviewers:
  - claude (diff) # the manager (Opus) reviews the diff; the implementer is a separate Fable session. No plan review: the only step is light and has a check
files:
  - apps/backend/plan/service.py
  - tests/test_plan_source_filter.py
  - plan/2026-12-12-1205-disabled-source-findings.md
dependencies: []
---

# Plan: findings of a disabled plan source leave the plan on the next re-process

Everything needed is on this page. PFactory, branch
`fix/1205-disabled-source-findings`, base `dev`. One session does the one
step; nothing is handed off.

## Decisions carried from the spec

- **Where:** `PlanService._enrich` in `apps/backend/plan/service.py`
  (starts at line 2283), inside the existing `if disabled:` branch
  (line 2313), before the infra block and the knowledge block.
- **What:** rebuild the working `enrichment` so that `infra` drops dict
  entries whose `adapter` is in `disabled[0]`, and `knowledge` drops dict
  entries whose `connector` is in `disabled[1]`. Entries that are not dicts
  stay, as in the existing filters.
- **Unchanged:** the two "replace prior snapshots" filters, the source
  resolution, the behaviour when `disabled` is `None` or empty, and every
  entry of a source that is not disabled (also when that source does not
  run this time).
- **Test:** in `tests/test_plan_source_filter.py`, calling `_enrich`
  directly. No migration of stored sessions.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 After a re-process with a source disabled, the enrichment holds no infra entry from a disabled adapter and no knowledge entry from a disabled connector | new test test_reprocess_drops_findings_of_disabled_sources; it fails before the change | pre-merge |
| O2 Entries from sources that are not disabled are handled as today | the same test keeps one old infra and one old knowledge entry of sources that are not disabled; the existing source tests pass unchanged | pre-merge |

## Steps

1. `tests/test_plan_source_filter.py`: add the test below at the end of
   the file, with the import `from plan.models import Enrichment, NormalizedPlan`
   next to the other `plan.` imports. Run it and see it fail. Then, in
   `apps/backend/plan/service.py` `_enrich`, extend the `if disabled:`
   branch (line 2313) after the two list filters:

   ```python
               enrichment = enrichment.model_copy(
                   update={
                       # A disabled source's earlier findings must not outlive it (#1205).
                       "infra": [
                           e
                           for e in enrichment.infra
                           if not (isinstance(e, dict) and e.get("adapter") in disabled[0])
                       ],
                       "knowledge": [
                           k
                           for k in enrichment.knowledge
                           if not (isinstance(k, dict) and k.get("connector") in disabled[1])
                       ],
                   }
               )
   ```

   The test:

   ```python
   def test_reprocess_drops_findings_of_disabled_sources(monkeypatch: pytest.MonkeyPatch) -> None:
       monkeypatch.setenv("PFACTORY_ENRICH_ADAPTERS", "kubernetes")
       monkeypatch.setenv("PFACTORY_ENRICH_CONNECTORS", "git-markdown")
       kept_infra = {"adapter": "terraform", "available": True}
       kept_knowledge = {"connector": "confluence", "title": "runbook"}
       plan = NormalizedPlan.model_validate(
           {
               "plan_id": "p1",
               "source_format": "markdown",
               "title": "deploy to kubernetes cluster",
               "description": "eks",
               "criteria": [],
           }
       ).model_copy(
           update={
               "enrichment": Enrichment(
                   infra=[{"adapter": "kubernetes", "available": True}, kept_infra],
                   knowledge=[{"connector": "git-markdown", "title": "old wiki page"}, kept_knowledge],
               )
           }
       )

       out = SERVICE._enrich(plan, ({"kubernetes"}, {"git-markdown"}))

       assert out.enrichment.infra == [kept_infra]
       assert out.enrichment.knowledge == [kept_knowledge]
   ```

   → verify by:
   ```bash
   V=/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_plan_source_filter.py tests/test_knowledge_wiring.py apps/web-server/tests/test_plan_sources.py
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   ```
   Expected: 24 passed (23 today plus the new test), and the ratchet says
   PASSED.
   Deps: none
   Traps:
   - Red first: with the test added and `service.py` untouched, the new
     test must fail on the `infra` assertion. Record that as `- 1 red:`.
   - `terraform` and `confluence` are not in the two environment variables,
     so neither source runs; their entries prove that only disabled
     sources are dropped. Do not register fakes for them.
   - The pre-commit hook fails on a stale `mcp` package in this venv
     (`test_mcp_remote_session_key`); commit with `--no-verify`, as the
     team brief says.
   - New test functions need `-> None` and typed arguments (mypy strict in
     the ratchet).
   - Do not reformat the rest of either file.

## Post-merge

1. Nothing to deploy for this issue. The fix reaches users with the next
   PFactory release.

## Tests

The two commands under step 1. `ruff format --check` on the two changed
files must report no change needed for the lines this plan adds.

## Rollback

Revert the squash commit on `dev`. A disabled source's old findings then
stay on the plan again, as before.

## Deviations

None yet.

## Evidence

- 1: `pytest -q tests/test_plan_source_filter.py tests/test_knowledge_wiring.py apps/web-server/tests/test_plan_sources.py` → 24 passed
- 1 red: `pytest -q tests/test_plan_source_filter.py -k reprocess_drops` (test added, service.py untouched) → 1 failed, AssertionError on `out.enrichment.infra == [kept_infra]`: the kubernetes entry was still there
- O1: `pytest -q tests/test_plan_source_filter.py -k reprocess_drops` → 1 passed
- O2: `pytest -q tests/test_plan_source_filter.py tests/test_knowledge_wiring.py apps/web-server/tests/test_plan_sources.py` → 24 passed, the 23 existing tests unchanged; the new test keeps the terraform and confluence entries

## Review triage

None yet.
- claude-diff r1: 2 findings
- claude-diff r1 F1 files: omits the intent and spec files in the diff => rejected: workflow artifacts outside files:
- claude-diff r1 F2 the filter also runs for the default (set(), set()) and makes one no-op copy => rejected: behaviour is correct; no change needed
