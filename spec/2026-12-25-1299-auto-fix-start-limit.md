---
status: approved
issue: 1299
intent: intent/2026-12-25-1299-auto-fix-start-limit.md
---

# Spec: Auto-Fix starts a limited number of runs per poll (#1299)

## Design

Decided by the manager on the owner's pre-approval of 2026-12-23.

- Setting `AUTO_FIX_MAX_STARTS_PER_ROUND` (`APP_` prefix), default 3, `ge=0`, 0 starts none.
- A poll sorts the new issues by number and starts the first N. Attempts count, not successes.
  The answer gains `waiting`; one log line gives it.
- Waiting issues get no spec, so later polls find them.
- One round per project: a non-blocking `fcntl.flock` on `<project>/.pfactory/auto_fix.lock`.
  A second poll returns empty with `busy: true`.
- A poll of a project whose local folder is missing is refused (`InputRejectedError`, 404). The
  lock must not create the folder: a missing clone could then not be cloned again.
- With the project's Auto-Fix off, a poll lists no new issues and starts none (`checked: 0`).
  Delegated tasks still advance. The single-issue start route (the button) is not gated.
- A round reads the switch again before each start, as a start can take minutes. Off stops the
  starts still to come (they count as `waiting`); a run already starting is not stopped.
- The page calls `check-new` only.
- A GitHub poll reads up to 1000 open issues, else older waiting issues drop out of view.
  GitLab and Azure DevOps stay at 100: a poll cannot start paid work there, and Azure DevOps
  fetches items one by one.
- The wider list needs two guards. A number repeated by offset paging counts once. An issue a
  task was already made from (`metadata.githubIssueNumber`, `POST /tasks`) is skipped. The
  `gh`/`mr`/`wi` marker counts only at the start of a spec name and only with `-` after the
  number, so a task named `001-gh2fa-setup` does not hide issue 2.

## Alternatives rejected

- A limit on running tasks: a new accounting of processes, and it does not bound one poll.
- A guard on the single-issue start route: the Auto-Fix button uses it on purpose.
- Removing Auto-Fix: the page reaches it, and delegation mode works and costs money.
- A shared lock helper like AIFactory's `_InboxLock`: PFactory has none; four lines of
  `fcntl`, as `services/project_paths.py` uses, are enough.

## Risks

- The lock is per node: replicas without a shared volume can still overlap.
- Polls that do not overlap each get the limit.
- More paid runs than before: GitHub issues older than the newest 100 now start too, oldest
  first, up to 3 per poll (36 an hour with one page open) until none are left. To hold it: turn
  Auto-Fix off, or set the limit to 0.
- Projects without a token list through `gh` with a 30 s timeout. A list that times out starts
  nothing. Timed on two large public repositories: about 10 s and 12 s for 1000 issues.
- If the oldest N keep failing before a spec is written, nothing newer starts.
- GitLab and Azure DevOps: an older waiting issue beyond the newest 100 can stay unstarted.

## Verification

- O1, O2: rounds of 3 then 2, limit 1, 0 and -1, a failed start counts, the oldest beyond 100.
- O3: two gathered polls start 1-3 once, the second is `busy`; two projects do not block each other.
- A missing project folder is refused and stays absent; no start.
- O5: a poll with Auto-Fix off lists and starts nothing, and still advances delegated tasks.
  Switched off during a round, no further issue starts.
- O4: a vitest on `useAutoFix`: timer and Refresh never call `startAutoFix`.
