---
status: approved
issue: 1205
intent: intent/2026-12-12-1205-disabled-source-findings.md
---

# Spec: findings of a disabled plan source leave the plan on the next re-process

## Design

One change in `PlanService._enrich` (`apps/backend/plan/service.py`).

`_enrich` already receives `disabled`, a pair of sets: disabled adapter
names and disabled connector names. Today it uses the pair only to shorten
the lists of sources it will run. In the same `if disabled:` branch, before
the infra block and the knowledge block, it now also rebuilds the working
copy of the enrichment:

- `infra` keeps every entry except dict entries whose `adapter` is in
  `disabled[0]`;
- `knowledge` keeps every entry except dict entries whose `connector` is in
  `disabled[1]`.

Nothing else changes. The two existing "replace prior snapshots" filters
stay as they are: they handle sources that run again. When `disabled` is
`None` or empty the function behaves exactly as today.

The test from the issue moves into `tests/test_plan_source_filter.py`,
which already covers project source filtering. It calls `_enrich` directly
on a plan that carries one old infra entry and one old knowledge entry
from sources that are now disabled, plus one old entry of each kind from a
source that is not disabled and not configured to run.

## Alternatives rejected

- **Drop the entries where `process` resolves the disabled sources.** The
  enrichment copy and the per-source filters live in `_enrich`; doing it
  there keeps one place that decides what stays.
- **Widen the two existing filters to "enabled or disabled".** Those
  filters only run inside `if adapters:` and `if connectors:`. When the
  disabled source was the only one, the block is skipped and the entries
  would stay.
- **Clear the whole enrichment on every re-process.** It would also drop
  findings of sources that were skipped this time (for example cloud
  adapters on a plan that is no longer cloud-relevant), which is a wider
  behaviour change than the issue asks for.
- **Clean stored sessions with a migration.** A session gets clean when it
  is processed again; nothing reads a disabled source's findings as
  authoritative before that. Not asked for.

## Risks

- **A finding the admin still wanted disappears.** Only when its source is
  disabled for the project, which is what disabling means. Enabling the
  source and processing again brings it back.
- **Entries that are not dicts.** The model types them as dicts; the filter
  keeps anything that is not a dict, as the existing filters do.
- No host or deployment is touched; the change takes effect with the next
  PFactory release.

## Verification

- O1: a new test in `tests/test_plan_source_filter.py` processes a plan
  with old `kubernetes` infra and `git-markdown` knowledge entries while
  both are disabled, and finds neither afterwards. It fails before the
  change with the message from the issue.
- O2: the same test keeps an old infra entry and an old knowledge entry
  from sources that are not disabled; `tests/test_plan_source_filter.py`,
  `tests/test_knowledge_wiring.py` and
  `apps/web-server/tests/test_plan_sources.py` pass with no existing test
  changed; the ruff and mypy ratchet passes.
