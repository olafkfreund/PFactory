---
status: approved
issue: 1310
intent: intent/2026-12-28-1310-follow-delegated.md
---

# Spec: delegated tasks are followed without an open page (#1310)

Decided by the manager on the owner's pre-approval of 2026-12-23.

## Design

- **Loop.** `server/background/delegation_follow.py`, started and cancelled by the server
  lifespan like the other background loops. `APP_DELEGATION_FOLLOW_INTERVAL_MINUTES`, default 5,
  `0` off. It scans only projects whose queue has a `delegated` item.
- **One at a time.** It takes the Auto-Fix round lock (`.pfactory/auto_fix.lock`, `flock`, the
  one `check_new_and_start_all` takes) and skips a project that is held. A page round that meets
  it answers `busy`, as for a second tab. Each transition still takes the task's hand-over claim
  and writes only an unchanged queue item (`_store`).
- **Reading.** Every state; `gh` `app/` names and `github-copilot` recognised; `#N` not followed
  by a digit; a pull request created more than 60 minutes before the hand-over does not count;
  an open or merged one wins over a closed one.
- **Declining.** Not when the provider raised, not when a list of 200 does not reach back past
  the oldest hand-over, and not when GitLab's `fetch_prs` dropped a merge request (it logs and
  drops one that fails to load; the file is hub-owned, so the scan notes the failed `fetch_pr`).
- **Events** are sent after all writes. The provider is built off the event loop.
- **Providers.** `github_provider.py` and `http_github_provider.py` are copied from the hub at
  `d17255876fe275e2fb1c78f985c33d95534c755c` (body with `gh`, listing with a token), and
  `HUB_SHA` moves there.

## Alternatives rejected

- A loop without the round lock: claim and compare-and-swap would keep writes correct, but two
  replicas would both ask the provider.
- Keep the scan in the round only and have the page poll with Auto-Fix off: still needs a page.
- A webhook receiver: more surface than asked.

## Risks

- A wrong `declined` can cost a second paid run. Guarded as above; a pull request that never
  names `#N` is still declined after 24 h.
- On the first check after the upgrade, old hand-overs with no pull request are declined.
- A page round that meets the loop starts nothing until the next poll.
- A GitLab project reads up to 200 merge requests with their diffs on every check.
- `flock` holds on one node; the chart keeps the data on one RWO volume.

## Verification

`tests/test_delegation_follow.py`, and every test file that names a changed module.
