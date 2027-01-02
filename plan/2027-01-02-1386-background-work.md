---
status: approved
issue: 1386
tiers:
  1: "light — two session options, with a test"
files:
  - tests/rmux/test_remote_control.py
  - apps/backend/core/client.py
  - tests/test_agent_env_sites.py
  - CHANGELOG.md
  - plan/2027-01-02-1386-background-work.md
dependencies: []
---

# Plan: no lost background work

## Why

PFactory closes a Claude session when its turn ends. An agent that waits for a command it started in the background loses that
work. AIFactory stopped a good app because of this (olafkfreund/AIFactory#2705).

## Proposed outcome

- **O1.** A Claude session has no background commands and no `Monitor` tool.

## Design

`create_client` sets `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, after the host's own values, and puts `Monitor` in
`disallowed_tools`, because the switch does not cover it. AIFactory has the same change, tried there with a real session.
Rejected: reading on after the end of the turn. A session could wait for a server it started.

Risk: a command longer than ten minutes is stopped instead of moved to the background. Its result was lost before too.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 no background commands | test on the options of the session | pre-merge |

## Steps

1. `apps/backend/core/client.py`: the switch and the tool → verify by `tests/test_agent_env_sites.py`
   Deps: none
   Traps: the host's own value must not bring it back
   Skills: none

## Tests

The test above, then the whole suite.

## Rollback

Revert the commit.

## Deviations

`tests/rmux/test_remote_control.py`: three tests failed when the suite ran twice in a row in one home, also without this
change, because the record of a running task outlived them. They no longer write it.

## Evidence

- 1: `pytest tests/test_agent_env_sites.py` → passed
- O1: `pytest tests/test_agent_env_sites.py -k background` → passed
