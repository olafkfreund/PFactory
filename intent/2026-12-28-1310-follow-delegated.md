---
status: approved
issue: 1310
author: olafkfreund
---

# Intent: delegated tasks are followed without an open page (#1310)

## Problem

`scan_delegated_tasks` has one caller, the Auto-Fix round, and that round runs only when the web
page asks for it and Auto-Fix is on. With no page open a pull request the agent opened or merged
is not noticed, and a declined hand-over stays `delegated`.

The scan also reads open pull requests only, does not recognise the `gh` author
`app/copilot-swe-agent`, reads no body with the `gh` provider, cannot list at all with a
project token, and finds `#12` in `#123`. Run on a timer as it is, it would decline delivered
work, and a declined task can be paid for a second time.

## Proposed outcome

- **O1.** The server follows delegated tasks at an interval, with Auto-Fix off and no page open,
  asks only for projects that have one, and starts nothing.
- **O2.** Only one replica, or the page's round, looks at a project at a time.
- **O3.** A provider that fails for one project does not stop the others.
- **O4.** A delivered pull request is noticed, whatever its state, and is never declined.
- **O5.** Nothing is declined on a list that was cut off or after a provider error.
- **O6.** The loop has one interval setting, `0` turns it off, and it stops with the server.

## Affected users and systems

Operators who delegate issues to Copilot or GitLab Duo; the model and agent bill; the provider's
rate limit.

## Constraints

No exception text in an HTTP answer. No new dependency. Every transition goes through the
hand-over claim. Vendored provider files equal the Factory hub.

## Open questions

None. Decided by the manager on the owner's pre-approval of 2026-12-23.
