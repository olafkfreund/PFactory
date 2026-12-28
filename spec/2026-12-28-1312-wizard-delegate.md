---
status: approved
issue: 1312
intent: intent/2026-12-28-1312-wizard-delegate.md
---

# Spec: a ticked "delegate" box never turns into a build here (#1312)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

- **Field.** `enableDelegation` on `TaskMetadata` (read back) and `TaskMetadataUpdate`
  (`POST /api/tasks` and update). An update also writes it to `task_metadata.json`, which
  overrides `requirements.json` on reading.
- **Start.** A ticked task whose project has no agent (not GitHub or GitLab), that has no linked
  issue (a positive whole number, or a string of digits; never a boolean), or that has no
  `spec.md`, gets 409 with a fixed text, before anything is written. An already handed-over task
  keeps its own answer. The same function decides whether Start hands over, so a ticked task never
  reaches spec creation from Start. Every route that makes a task (wizard, `POST /api/tasks`,
  Auto-Fix, GitHub import) writes `spec.md`, so only a task that lost it is refused for that.
- **End of spec creation.** A run that was already going starts no build for a ticked task: it
  goes to `backlog` and its log says "Press Start".
- **Recover and plan approval.** They start builds but cannot hand over, so for a ticked task
  they restart nothing and say "Press Start". An approved plan leaves the task in `backlog`.
- **Queue record.** Already there (#1308): `run_delegation` writes it under the hand-over claim,
  keyed by issue and repository, and marks it `delegated` only after the assignment was accepted.
  The follower reads only `delegated`; the Auto-Fix round skips issues named in
  `metadata.githubIssueNumber`. No new code.
- **Page.** The page no longer writes `in_progress` before Start: the server records the status
  itself on every successful start. The card shows `in_progress` at once, in the page only.
  `startTask` returns the answer; on a refusal or failure the store shows the text, puts the card
  back and reads the tasks again, so the card is where the server has it (as AIFactory does). A
  duplicate click has no answer and leaves the card as it was.
- **Project default.** Stored under the same key as a tick, so the code cannot tell them apart.
  Only Auto-Fix applies it, to GitHub tasks with an issue number, which can be handed over. Such
  a task is also no longer restarted by Recover or plan approval. Auto-Fix itself is unchanged.

## Alternatives rejected

- A guard in `refuse_start`, which every run passes: it would also stop Auto-Fix's local run for
  a provider without an agent.
- Handing over from Recover and plan approval: a second route that starts paid agent work.
- Writing the queue record only after acceptance: the earlier `planning` record is what shows a
  hand-over in progress (#1305, #1308).

## Risks

- Every ticked task made in the wizard is now refused, as none has a linked issue.
- A task whose provider was changed after Auto-Fix ticked it is refused by Start.
- The box cannot be unticked in the page; the text says to create the task again.
- Unchanged: two tasks linked to one issue share one queue record.
- A run already going when the box is ticked is not stopped. Spec creation runs `run.py`, which
  may code within that same run; only what would be started after it ends is held back.
- Start on a completed task now gets 400 from the server; before, the page first wrote
  `in_progress` over `done`.
- The page's write also refreshed the shared board row; it is now refreshed by the run's own
  progress. Not checked with several replicas.

## Verification

`tests/test_wizard_delegate_1312.py`, and every test file that names a changed module. The page
change is tested in `task-store.test.ts`, including the text shown, and by the type check.
