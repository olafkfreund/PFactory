---
status: approved
issue: 1222
author: Olaf Krasicki-Freund
---

# Intent: auto-fix queue edits are not lost when they overlap

## Problem

The auto-fix queue lives in `projects.json`. PR #1210 made the other writers of
that file hold its lock from load to save. The queue edits still do not: they
read the queue, build the new one, and only then take the lock to write it. Two
overlapping edits can therefore lose one.

The delegation tracker has the same fault with a longer gap. It reads an item,
waits for the git provider, and then writes the whole item back. A change made
to that item during the wait is overwritten.

Reach: inside one web-server process the add-or-update step itself has no
`await`, so losing a different item needs a second process or thread writing
the queue (the chart runs one replica by default, and allows more when rmux is
off). The tracker case needs only one process.

## Proposed outcome

- **O1.** Two overlapping queue edits for different issues both stay in the queue.
- **O2.** A tracker result worked out from an item that has since changed does not overwrite the newer item.
- **O3.** With no overlap, the tracker still moves a delegated item to `in_review` or `declined` as before.

## Affected users and systems

The auto-fix queue of the PFactory web server: single-issue start, "check new",
and the delegation tracker.

## Constraints

- No change to the `projects.json` format or to any API response shape.
- Follow the pattern of #1210 (`updating_projects`); no new lock, no new dependency.
- No `await` inside the locked block.

## Open questions

None.
