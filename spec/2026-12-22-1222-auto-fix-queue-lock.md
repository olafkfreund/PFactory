---
status: draft
issue: 1222
intent: intent/2026-12-22-1222-auto-fix-queue-lock.md
---

# Spec: auto-fix queue edits are not lost when they overlap

## Design

1. `apps/web-server/server/services/auto_fix_service.py`:
   `_upsert_queue_item` does its whole read, change and write inside one
   `updating_projects()` block. `_set_queue` (replace the whole queue) is
   deleted: its only caller is `_upsert_queue_item`, and a writer that takes a
   ready-made queue invites the same fault again.
2. `_upsert_queue_item` gets an optional keyword `expected` and returns `bool`.
   With `expected`, it writes only when the stored item with that key still
   equals `expected`; a changed or missing item is left alone, nothing is
   written (no empty `settings` or `autoFix` is created) and it returns `False`.
   A missing project also returns `False`.
3. `apps/web-server/server/services/delegation_tracker.py`: both writes pass
   `expected=item` (the item read before the provider call). The item is added
   to `promoted` / `declined`, and the status event is sent, only when the write
   happened. A skipped item is looked at again on the next poll if it is still
   `delegated`.

Decision on the tracker (safest option inside the issue's goal): skip rather
than overwrite or merge. Skipping loses nothing, because the tracker's result is
derived from the provider and is worked out again on the next poll.

Decision on `start_auto_fix`: its second write (the `delegated` outcome) stays
unconditional. It records the outcome of the delegation runner, which has
already acted at the provider (comment, assignment where supported), so dropping
it would lose information. It builds its item from its own call, not from a
queue read.

## Alternatives rejected

- An `asyncio.Lock` per project: covers one process only; the file lock exists.
- Passing a mutate callback to `_set_queue`: an abstraction with one caller.
- Merging only the tracker's fields into the stored item: would still mark a
  restarted item `declined` or `in_review` from a stale reading.
- A version number on each item: changes the stored format.

## Risks

- The lock blocks the calling thread while held. The block is a list search and
  one file write, as `_set_queue` did.
- The file lock is per node. The chart keeps the registry on one RWO volume.
- Two overlapping starts of the same issue still write one item; the later write
  wins. That is one item with one status, not a lost queue entry. Creating the
  spec directory in that case is a separate matter, not covered here.

## Verification

- O1: a test starts a second `_upsert_queue_item` at the first one's read of the
  registry and asserts both items are stored (fails before the fix).
- O2: a test changes the item while the fake provider call runs and asserts the
  newer item stays, nothing is reported and no status event is sent (fails
  before the fix).
- O3: the same test without the change asserts `in_review` / `declined`.
