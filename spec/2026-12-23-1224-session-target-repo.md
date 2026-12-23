---
status: approved
issue: 1224
intent: intent/2026-12-23-1224-session-target-repo.md
---

# Spec: report the target repository on plan session rows and completion events

## Design

Decided by the manager on the owner's pre-approval of 2026-12-23, and changed after three reviews.

- `ProjectAccess.configured: bool = False`. `require_repo_project_role` sets it when a record
  matches the repository, has a `source` other than `plan-session`, and is in the same
  organisation as the authorised project. The role was checked in that organisation. A record
  the caller can only view elsewhere never counts. The authorised project does not change. The
  intake fallback for an unregistered repository keeps false.
- `PlanSession.repo_configured: bool = False`, stamped by every intake that takes a repository:
  `ingest-text`, file upload, `from-issue` and MCP `ingest-approved`. It is stored in the session
  payload like every other field; no schema change. Each intake sets it explicitly, and
  `_ingest_org` sets false when there is no repository.
- `ingest-approved` takes `provider` and `repo` from the caller. With `provider: github` and a
  prefix for another host the two disagree, so the flag is false. Other intake paths have no
  `provider` input, or check the prefix already.
- `PlanSession.target_repo`: null unless `repo_configured`. Then `owner/name`, or
  `provider:path` for a host other than GitHub, the form the rest of the suite already parses.
  A prefix that repeats the session's provider is dropped first, so it appears once.
  Slashes and a trailing `.git` are trimmed as `canonical_repo_ref` does. A URL, an SSH form, a
  repeated or mismatched prefix or an empty segment gives null; nothing is converted.
- `summary()["repo"]` and the event's top-level `repo` both read `target_repo`. The key is always
  present; the value is null when unknown. The usage snapshot uses the same event builder.
  CFactory reads the row (`adapters/pfactory.py`). Its `CompletionEvent` has no `repo` field
  today, so it drops the event's value: a CFactory follow-up.

## Alternatives rejected

- Report `session.repo` as it is: typed input would decide visibility.
- Report `emit_repo`: it is where the epic lives, and the emit caller types it.
- Trust any issue intake (`origin_issue_number` set): `from-issue` takes `repo` from the caller,
  does not check that the issue exists with stages off, and admits an unregistered repository
  for any org member. That is free caller input. The manager's first rule named issue intake as
  a source; an issue intake now counts only for a configured repository. To restore it, add
  `or self.origin_issue_number is not None` to `target_repo`.
- Look the registry up when the row is read: the backend has no registry, and
  `ensure_tracked_project` registers typed input right after intake, so a read-time lookup would
  trust it.
- Count any record the caller can see: a viewer in another organisation would configure a
  repository that the authorised organisation only typed.
- Report only issue intake: CFactory runs cards through `ingest-text`, so those would stay null.
- Take only the first matching record: a `plan-session` record can come before a configured one
  (a project may gain `settings.githubRepo` later), and the order would decide the answer.

## Risks

- A repository with no configured project stays null, issue intakes included. The item stays
  admin-only, which is today's behaviour. Adding the project fixes later sessions.
- A record with no `source` counts as configured. Only `ensure_tracked_project` marks typed
  records.
- A session keeps the value of its first intake. A resubmitted `ingest-approved` or
  `from-issue` that reuses a session does not update it.
- Sessions stored before this change read null.
- During a rolling deploy an old replica that saves a new session drops `repo_configured`; the
  value then reads null. It fails closed.

## Verification

- O1: route tests for `ingest-text`, file upload, `from-issue` and `ingest-approved`; each reads
  the row, and the `ingest-text` and shape tests read the event.
- O2: typed repository, `plan-session` record, unregistered issue intake, URL and malformed
  forms, repeated or mismatched prefixes, a record in another organisation and a missing
  repository give null.
- Qualified repositories: tests for all four intake paths.
