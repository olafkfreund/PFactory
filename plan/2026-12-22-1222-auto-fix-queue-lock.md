---
status: approved
issue: 1222
spec: spec/2026-12-22-1222-auto-fix-queue-lock.md
tiers:
  1: "heavy — concurrency: the queue's read, change and write move under one lock"
  2: "heavy — concurrency: the tracker writes only if the item is unchanged"
  3: "light — one changelog line, checked by reading the diff"
reviewers:
  - codex  # plan review of this draft, asked for by the task
  - codex (diff)  # implementer is expected to be Claude, so another provider reads the diff
files:
  - plan/2026-12-22-1222-auto-fix-queue-lock.md
  - apps/web-server/server/services/auto_fix_service.py
  - apps/web-server/server/services/delegation_tracker.py
  - tests/test_projects_json_lock.py
  - CHANGELOG.md
dependencies: []
---

# Plan: auto-fix queue edits are not lost when they overlap

Base: `origin/dev` at 8225e1f4; PR targets `dev`. Line numbers are from that
commit. Follow #1210: `updating_projects()` in
`apps/web-server/server/services/project_paths.py` loads under the file lock and
writes back only if something changed. It is not re-entrant: inside the block
never `await`, and never call another writer of the registry.

Approved decisions:

- `_upsert_queue_item` is the only queue writer; `_set_queue` is deleted.
- The tracker skips an item that changed since it read it. It does not
  overwrite and does not merge; the next poll looks again.
- `start_auto_fix`'s two writes stay unconditional: they record its own call
  and, for the second, the delegation runner's outcome.
- No new lock, no format change, no dependency.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 overlapping edits of different issues both stay | `test_two_queue_edits` | pre-merge |
| O2 a stale tracker result does not overwrite a newer item | `test_tracker_writes_only_an_unchanged_item` (edited cases) | pre-merge |
| O3 the tracker behaves as before with no overlap | `test_tracker_writes_only_an_unchanged_item` (unedited cases) | pre-merge |

## Steps

1. Red first, then fix.
   `tests/test_projects_json_lock.py`:
   - `Rival` (line 27) becomes `Callable[..., Callable[[], dict[str, Any]]]`;
     `_arm` (line 56) takes `edit: Callable[[], object] = _locked_toggle` and
     the thread runs `edit`.
   - Add a helper and the two-edit test:

         def _item(number: int, **extra: Any) -> dict[str, Any]:
             return {"issueNumber": number, "repo": "o/r", "status": "delegated", **extra}

         def test_two_queue_edits(rival: Rival) -> None:
             finish = rival(1, lambda: auto_fix_service._upsert_queue_item("p1", _item(2)))
             auto_fix_service._upsert_queue_item("p1", _item(1))
             queue = finish()["p1"]["settings"]["autoFix"]["queue"]
             assert sorted(q["issueNumber"] for q in queue) == [1, 2]

   - Run it on the unchanged code and record the failure as `1 red`.
   - Add the refused-write test:

         def test_a_missing_expected_item_writes_nothing(registry: Path) -> None:
             before = registry.read_bytes()
             assert not auto_fix_service._upsert_queue_item("p1", _item(1), expected=_item(1))
             assert registry.read_bytes() == before

   - `test_set_queue` (line 105) becomes `test_upsert_queue_item`: same rival,
     calls `_upsert_queue_item("p1", _item(1))`, asserts the queue is
     `[_item(1)]` and `disabledPlanSources` survived.
   - The missing-project parametrize (line 229) calls
     `_upsert_queue_item("missing", _item(1))`.

   `apps/web-server/server/services/auto_fix_service.py` lines 109-133: replace
   `_set_queue` and `_upsert_queue_item` with

       def _upsert_queue_item(
           project_id: str, item: dict[str, Any], *, expected: dict[str, Any] | None = None
       ) -> bool:
           """Add or update a queue item keyed by issueNumber+repo.

           The queue is read and written under one lock (#1222). With ``expected``,
           store only if the stored item still equals it. Returns False, and writes
           nothing, when the project is missing or ``expected`` no longer matches.
           """
           from .project_paths import updating_projects

           key = (item["issueNumber"], item.get("repo", ""))
           with updating_projects() as projects:
               if project_id not in projects:
                   return False
               # Look up without creating anything, so a refused write changes nothing.
               settings = projects[project_id].get("settings") or {}
               queue = (settings.get("autoFix") or {}).get("queue", [])
               for i, existing in enumerate(queue):
                   if (existing["issueNumber"], existing.get("repo", "")) == key:
                       if expected is not None and existing != expected:
                           return False
                       queue[i] = item
                       return True
               if expected is not None:
                   return False
               settings = projects[project_id].setdefault("settings", {})
               auto_fix = settings.setdefault("autoFix", dict(DEFAULT_AUTO_FIX_CONFIG))
               auto_fix.setdefault("queue", []).append(item)
           return True

   The two calls in `start_auto_fix` (lines 511, 535) do not change.
   → verify by `apps/backend/.venv/bin/pytest tests/test_projects_json_lock.py -q`
   Deps: none
   Traps: `get_queue` stays for readers; do not call it inside the block.
   Skills: none

2. Red first, then fix.
   `tests/test_projects_json_lock.py`: import `delegation_tracker` from
   `server.services`, `SimpleNamespace` from `types` and `AsyncMock` from
   `unittest.mock`, and add

       @pytest.mark.parametrize("found", [True, False])  # PR found -> in_review, else declined
       @pytest.mark.parametrize("edited", [True, False])
       def test_tracker_writes_only_an_unchanged_item(
           registry: Path, monkeypatch: pytest.MonkeyPatch, found: bool, edited: bool
       ) -> None:
           old = _item(1, delegatedAt="2000-01-01T00:00:00+00:00")
           auto_fix_service._upsert_queue_item("p1", old)
           pr = SimpleNamespace(author="copilot", title="Fix #1", body="", number=7, url="u")

           class Provider:
               provider_type = "github"

               async def fetch_prs(self, filters: object) -> list[Any]:
                   if edited:
                       auto_fix_service._upsert_queue_item("p1", _item(1, status="building"))
                   return [pr] if found else []

           monkeypatch.setattr(auto_fix_service, "_provider_for", lambda _id: Provider())
           emit = AsyncMock()  # the item has no specId, so the real one would send nothing
           monkeypatch.setattr(delegation_tracker, "_emit_status", emit)
           summary = asyncio.run(delegation_tracker.scan_delegated_tasks("p1"))
           [stored] = auto_fix_service.get_queue("p1")
           moved = "in_review" if found else "declined"
           assert stored["status"] == ("building" if edited else moved)
           assert len(summary["promoted"]) + len(summary["declined"]) == (0 if edited else 1)
           assert [c.args[2] for c in emit.await_args_list] == ([] if edited else [moved])

   Run it before the tracker change and record the `edited` failures as `2 red`.

   `apps/web-server/server/services/delegation_tracker.py` lines 127-154: keep
   building `updated` as now; in both branches wrap the append and the
   `_emit_status` call in
   `if _upsert_queue_item(project_id, updated, expected=item):`. The `continue`
   after the match branch stays outside that `if`, so a matched item is never
   also considered for decline.
   → verify by `apps/backend/.venv/bin/pytest tests/test_projects_json_lock.py -q`
   Deps: 1
   Traps: `item` must not be mutated (`updated = dict(item)` already copies it).
   Skills: none

3. `CHANGELOG.md`, `## Unreleased` → `### Bug Fixes`: one line for #1222
   (overlapping auto-fix queue edits no longer drop one another; the delegation
   tracker no longer overwrites an item that changed while it waited).
   → verify by `git diff CHANGELOG.md`
   Deps: 2
   Traps: none
   Skills: none

## Tests

Run from the repo root with a temporary `HOME`, at most 6 workers, `authlib<1.10`.
A fresh worktree needs `apps/backend/.venv` built as `.github/workflows/ci.yml`
(job `backend (ruff + pytest)`) builds it.

    apps/backend/.venv/bin/pytest tests/test_projects_json_lock.py \
      tests/test_delegation_v1_gaps.py tests/test_auto_fix_pull_on_poll.py \
      apps/web-server/tests/test_repo_only_path_655.py \
      apps/web-server/tests/test_github_token_kwarg_365.py -q
    GRAPHITI_ENABLED=false APP_DISABLE_AUTH=true \
      apps/backend/.venv/bin/pytest tests/ apps/web-server/tests/ -m "not slow" -q -n 6
    PATH="$PWD/apps/backend/.venv/bin:$PATH" apps/backend/.venv/bin/python \
      scripts/ratchet_lint.py --base origin/dev --package apps/backend \
      --package apps/web-server --package scripts

Run the ratchet after committing the code: it compares `origin/dev...HEAD`.

Expected: all pass, no new ruff or mypy violations. Drop `-n 6` if
`pytest-xdist` is not installed, and say so.

## Rollback

Revert the merge commit. No stored data changes shape.

## Deviations

None yet.

## Evidence

- 1 red: `pytest tests/test_projects_json_lock.py -q` on the unchanged code → `test_two_queue_edits` failed (one edit lost) and `test_a_missing_expected_item_writes_nothing` failed (no `expected` yet)
- 2 red: same run → `test_tracker_writes_only_an_unchanged_item[True-True]` and `[True-False]` failed
- 1, 2: touched files listed under Tests → 49 passed, 1 failed (`test_terminal_buffer_falls_back_to_home_not_cwd`, which fails the same way on unchanged `origin/dev` with this file selection)
- 1, 2: `pytest tests/ apps/web-server/tests/ -m "not slow" -n 6` → 6891 passed, 2 failed, 53 skipped: `test_multi_arch_buildable` (registry 401 on a local image pull) and `test_never_returns_slash_tmp` (also fails on unchanged `origin/dev`)
- 1, 2: `scripts/ratchet_lint.py --base origin/dev` → PASSED, no new ruff or mypy violations
- diff r1 fix: with `origin/dev` production code and a rival delayed 0.7 s, `test_two_queue_edits` fails; on the fixed code the file is 21 passed with the same delay; full run 6911 passed, the same 2 failures, 53 skipped
- 3: one line under `CHANGELOG.md` `## Unreleased` → `### Bug Fixes`

## Review triage

- codex r1: 3 findings
- codex r1 F1 [blocker] a refused tracker write could still write empty containers to the registry => fixed (plan/2026-12-22-1222-auto-fix-queue-lock.md)
- codex r1 F2 [blocker] the tracker test could not detect a status event for a skipped item => fixed (plan/2026-12-22-1222-auto-fix-queue-lock.md)
- codex r1 F3 the reason given for the unconditional second start write was too strong => fixed (plan/2026-12-22-1222-auto-fix-queue-lock.md)
- codex r2: 1 finding
- codex r2 F1 the spec still said the runner had already acted at the provider => fixed (spec/2026-12-22-1222-auto-fix-queue-lock.md)
- codex (diff) r1: 1 finding
- codex (diff) r1 F1 `test_two_queue_edits` could pass on unlocked code when the rival thread was slow => fixed (tests/test_projects_json_lock.py: the `rival` fixture fails if the lock is free while the rival still runs)
