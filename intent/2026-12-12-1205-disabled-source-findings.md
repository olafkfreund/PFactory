---
status: approved
issue: 1205
author: olafkfreund
---

# Intent: findings of a disabled plan source leave the plan on the next re-process

## Problem

A project admin can disable a plan source (an infra adapter such as
`kubernetes`, or a knowledge connector such as `git-markdown`) for a
project. When the plan is processed again, the Enrich stage stops asking
that source. But the findings the source attached on an earlier run stay in
`plan.enrichment`, and `process` stores that plan back on the session. So
those findings still reach Decompose and review, although the admin turned
the source off.

The cause is in `PlanService._enrich` (`apps/backend/plan/service.py`,
near line 2283). Its "replace prior snapshots" filters drop old entries
only for sources that are still enabled. Found in #1195 and confirmed with
a failing test against dev `759a8956`:

```
AssertionError: findings of disabled sources still on the plan: ['git-markdown', 'kubernetes']
```

## Proposed outcome

- **O1.** After a plan is processed again with a source disabled, the plan's
  enrichment holds no infra entry from a disabled adapter and no knowledge
  entry from a disabled connector.
- **O2.** Entries from sources that are not disabled are handled as today:
  an entry from a source that is neither disabled nor run this time stays
  on the plan, and the existing tests pass unchanged.

## Affected users and systems

- `apps/backend/plan/service.py` (`PlanService._enrich`) and one test file
  under `tests/` in PFactory.
- Project admins who disable a source, and everyone who reads the plan's
  enrichment afterwards (Decompose, review).

## Constraints

- Only entries of disabled sources are dropped. A source that is merely not
  configured in the deployment, or skipped because the plan is not
  cloud-relevant, keeps its old entries, as today.
- No change to how sources are resolved, to the API or to stored sessions
  that are not processed again.
- No deploy, cluster or secret change is needed to prove it.

## Open questions

None.
