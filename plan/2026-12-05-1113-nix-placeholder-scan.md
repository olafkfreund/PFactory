---
status: approved
issue: 1113
spec: spec/2026-12-05-1113-nix-placeholder-scan.md
coders:        # this wave is Claude-only by owner decision; every step is independent of the others
  1: claude    # independent: no Deps, passes its own check alone
  2: claude    # independent: no Deps, documentation only
  3: claude    # independent: no Deps, passes its own check alone
  4: claude    # independent: no Deps, documentation only
tiers:
  1: "light — one test added to one file, checked by the test itself"
  2: "light — documentation, one file, about 12 lines"
  3: "light — documentation, one bullet, checked by tests/test_skills.py"
  4: "light — one changelog line"
reviewers:
  - codex (plan)   # reads this draft against the repo before approval
  - codex (diff)   # a provider other than the implementer reads the final diff
files:
  - tests/test_content_trust_routing.py
  - guides/agent-handoff.md
  - .claude/skills/handover-to-pfactory/SKILL.md
  - CHANGELOG.md
  - plan/2026-12-05-1113-nix-placeholder-scan.md   # Deviations, Evidence, Review triage
dependencies: []
---

# Plan: document and pin the angle-bracket `system` scan match

**Notation, read first.** This file writes the placeholder as `&lt;system&gt;` (HTML entities)
because the file itself may be ingested and scanned. Wherever a step gives text to put into a
file, replace `&lt;` with a real less-than sign and `&gt;` with a real greater-than sign. The
files you edit must contain the literal characters, not the entities.

## Approved decisions (from the spec)

- **The scanner is not changed.** `apps/backend/plan/detect/content_scan.py` is a security
  control. Whether it should ignore a dot-delimited `&lt;system&gt;` inside a code span is an open
  owner decision. Do not edit that file, and do not edit anything else under `apps/`.
- **The fixtures are not changed.** `tests/fixtures/factory_artifacts/3865/spec.md` (line 24) and
  `plan.md` (lines 315 and 317) contain the angle-bracket form and stay as they are. No test
  relies on them being flagged (checked: 59 tests in `tests/test_ingest_approved.py`,
  `tests/test_ingest_artifacts.py` and `tests/test_mcp_stdio_proxy.py` pass either way).
- **One test pins the pattern-level fact:** the angle-bracket form in a code span is flagged, the
  `${system}` form is clean.
- **Two notes**, in `guides/agent-handoff.md` and `.claude/skills/handover-to-pfactory/SKILL.md`.
  Neither file mentions `ingest-approved` today, so each note names the scanned channels itself.
- **No threat-model line.** `docs/security/untrusted-content-threat-model.md` is not in this
  repo (it is in the Factory repo). Do not create it here.
- **One changelog line** under `## Unreleased`.
- **The pull request says `Refs #1113`, not `Closes #1113`.** Its body states that the scanner is
  unchanged and that exempting `.&lt;system&gt;.` inside code spans remains an owner decision.

Facts the notes rely on, all on `origin/dev` at `6fdf1d6d`:

- the pattern (`content_scan.py:32`, case-insensitive) is: less-than, optional whitespace,
  `system`, optional whitespace, greater-than;
- the scan runs only when `plan.content_trust == "untrusted_user_content"`
  (`apps/backend/plan/service.py:1941`); that is GitHub issue and discussion bodies
  (`apps/backend/plan/models.py:194-197`), spec-kit workspaces
  (`apps/backend/plan/ingest/speckit.py:293`) and approved artifacts
  (`apps/backend/plan/ingest/artifacts.py:81`); portal, CLI, MCP `plan_ingest`, agent and
  CFactory text is `trusted` and the verdict is `skipped`;
- a `flagged` verdict forces `autonomy_tier` to `hard` (`apps/backend/plan/service.py:1923`,
  `apps/backend/plan/service_helpers.py:147`).

## Steps

1. `tests/test_content_trust_routing.py`, after line 91 (the end of
   `test_scan_text_flags_injection_payloads`, which starts at line 87) and before
   `test_route_tier_injection_flag_forces_hard`: add this test, with two blank lines on each
   side, replacing the entities as described under Notation:

   ```python
   def test_scan_text_flags_angle_bracket_system_placeholder() -> None:
       # Pins today's behaviour (#1113): the Nix placeholder matches the role-tag pattern even
       # inside a code span. Changing the scanner is an owner decision; update this test with it.
       assert scan_text("`packages.&lt;system&gt;.factory-cli`")
       assert scan_text("`packages.${system}.factory-cli`") == []
   ```

   → verify by `apps/backend/.venv/bin/python -m pytest tests/test_content_trust_routing.py -q`
   from the repo root: 18 passed (17 on `origin/dev` at `6fdf1d6d`; if a rebase changed
   the base count, the result is that count plus one).
   Deps: none
   Traps: `scan_text` is already imported at line 29; add no import. Plain string literals only:
   an f-string would try to format `{system}`. Ruff's line limit applies (see `ruff.toml`); keep
   the comment lines within it. Do not add the case to the existing test: a separate test names
   the decision when it fails.

2. `guides/agent-handoff.md`: insert a new section immediately before `## What you get back`
   (line 85), followed by one blank line. Replace the entities as described under Notation:

   ```markdown
   ## Injection scan on untrusted intake

   PFactory scans untrusted intake text for prompt-injection payloads: GitHub issue and
   discussion bodies, spec-kit workspaces, and approved intent/spec/plan artifacts sent to
   `POST /api/mcp-stdio/plan/sessions/ingest-approved`. Text an agent sends through `plan_ingest`
   is trusted and is not scanned. A match flags the plan and forces the hard tier, so a human
   has to review it.

   A literal `&lt;system&gt;` matches even inside a code span. That catches the Nix flake
   placeholder `packages.&lt;system&gt;.x`. In intent, spec and plan files write `${system}`
   instead.

   ```

   → verify by all of these (replace the entities in the commands too):
   - `grep -n 'Injection scan on untrusted intake' guides/agent-handoff.md` → one hit, above
     `## What you get back`;
   - `grep -cF 'packages.&lt;system&gt;.x' guides/agent-handoff.md` → `1`;
   - `grep -cF '${system}' guides/agent-handoff.md` → `1`;
   - `grep -cE 'ingest-approved|spec-kit workspaces|forces the hard tier' guides/agent-handoff.md`
     → `3` (the three facts sit on three different lines);
   - `grep -c '&lt;' guides/agent-handoff.md` → `0` (no entity left behind);
   - `git diff origin/dev -- guides/agent-handoff.md` shows only the added section.
   Deps: none
   Traps: the file must hold real angle brackets, not entities. Keep the text outside any fenced
   block of the guide (the last fence above line 85 closes at line 71). Do not describe a waiver here:
   the code forces the hard tier; which readiness failures follow depends on the plan.

3. `.claude/skills/handover-to-pfactory/SKILL.md`, `## Notes` (line 136): add one bullet after
   the bullet that ends `provably the work that was approved.` (line 142) and before the
   `/pfactory-watch` bullet (line 143). Replace the entities as described under Notation:

   ```markdown
   - Untrusted intake (GitHub issue and discussion bodies, spec-kit workspaces, approved
     intent/spec/plan artifacts) is scanned for prompt-injection payloads; a match forces the
     hard tier and human review. A literal `&lt;system&gt;` matches even in a code span, so write
     the Nix placeholder as `packages.${system}.x`, not `packages.&lt;system&gt;.x`. Text sent
     through `plan_ingest` is trusted and is not scanned.
   ```

   → verify by
   `apps/backend/.venv/bin/python -m pytest tests/test_skills.py tests/test_well_known_agent_skills.py -q`
   (all pass; this only proves the skill file still parses) and, with
   `F=.claude/skills/handover-to-pfactory/SKILL.md` and the entities replaced in the commands:
   - `grep -cF 'packages.&lt;system&gt;.x' $F` → `1`;
   - `grep -cF 'packages.${system}.x' $F` → `1`;
   - `grep -cE 'spec-kit workspaces|hard tier and human review' $F` → `2`;
   - `grep -c '&lt;' $F` → `0`;
   - `git diff origin/dev -- $F` shows only the added bullet.
   Deps: none
   Traps: do not touch the YAML frontmatter (lines 1-15); `tests/test_skills.py` parses it. Do
   not edit `companion-skills/aifactory-handover-to-pfactory/SKILL.md`: it is a different
   document for another repo and nothing enforces a mirror.

4. `CHANGELOG.md`: under `## Unreleased` (line 3), before `## 0.9.8` (line 5), add:

   ```markdown
   ### Documentation

   - **intake scan (#1113):** the agent handoff guide and the handover skill say that a literal
     `&lt;system&gt;` in untrusted intake (for example the Nix placeholder
     `packages.&lt;system&gt;.x`) is flagged for human review, and that `${system}` is the
     spelling to use. A test pins that behaviour. The scanner is unchanged.
   ```

   Replace the entities as described under Notation. → verify by `sed -n 1,14p CHANGELOG.md`:
   `## Unreleased`, blank line, the subsection, blank line, `## 0.9.8`.
   Deps: none
   Traps: other pull requests of this wave also write under `## Unreleased`. If the section
   already has a `### Documentation` subsection after a rebase, add the bullet to it instead of
   a second heading. Do not bump any version file: the `version-sync` pre-commit hook compares
   them.

## Post-merge

1. Nothing to deploy. The owner decides on the issue whether the scanner should exempt a
   dot-delimited `&lt;system&gt;` inside code spans, and closes or re-scopes #1113.
2. Optional, in the Factory repo: one line beside the fail-closed scan rule in
   `docs/security/untrusted-content-threat-model.md`. It is a separate change there.

## Tests

From the repo root, with `apps/backend/.venv` present (in a worktree:
`ln -sfn /mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv apps/backend/.venv`):

- `apps/backend/.venv/bin/python -m pytest tests/test_content_trust_routing.py -q` → all pass,
  one more test than on `origin/dev`.
- `apps/backend/.venv/bin/python -m pytest tests/test_skills.py tests/test_well_known_agent_skills.py tests/test_ingest_approved.py tests/test_ingest_artifacts.py -q`
  → all pass.
- `git diff origin/dev --stat -- apps tests/fixtures` → empty.
- `git diff origin/dev --name-only` → only the paths in `files:` plus the intent and spec files.

After the pull request is opened, check its body (`gh pr view <n> --json body -q .body`):

- it contains `Refs #1113` and no `Closes #1113`, `Fixes #1113` or `Resolves #1113`;
- it says the scanner is unchanged;
- it says that exempting the dot-delimited placeholder inside code spans remains an owner
  decision;
- it links `intent/`, `spec/` and `plan/2026-12-05-1113-nix-placeholder-scan.md`.

Never skip the commit hooks.

## Rollback

`git revert` the implementation commit. Nothing at runtime changes, so no deploy or data step.

## Draft review

One round, Codex CLI (`codex exec --sandbox read-only`, reviewer contract), 2026-12-05, on the
draft at `14c03a25`. Verdict: NOT READY, two confirmed findings, both fixed in this file before
approval. No second round was run: both fixes add checks and change no decision.

- CONFIRMED (blocker): the checks of steps 2 and 3 could pass with the notes missing or empty
  (a heading-only grep; `tests/test_skills.py` only looks for tool names already present; the
  entity greps accept zero). Fixed: both steps now grep for the two spellings, the scanned
  channels and the hard tier, and inspect the file diff.
- CONFIRMED: nothing checked the pull request body for `Refs #1113` and the owner-decision
  statement. Fixed: a body check is added under Tests.
- REFUTED by the reviewer (minor, plan was wrong): the guide's last fence above line 85 closes
  at line 71, not 79. The insertion point was right; the trap text is corrected.
- CONFIRMED claims: the two assertions of step 1 against the scanner; 17 tests collected in
  `tests/test_content_trust_routing.py`; the scanned and trusted channels; flag forces `hard`.
- UNVERIFIED by the reviewer: that the 59 fixture and proxy tests pass with either spelling in
  the fixtures. Its read-only sandbox could not run pytest (no temporary directory). The
  designer ran that check in the worktree: 59 passed with the fixtures reworded, then the
  fixtures were restored with `git checkout`.

## Deviations

Steps 1-4 were implemented as written, one commit per step. One change after the diff review:

- Steps 2 and 3, wording: "spec-kit workspaces" was too broad. Spec-kit intake scans only the
  text it selects as `raw_text`: `spec.md` when present, otherwise `plan.md`, otherwise
  `tasks.md` (`apps/backend/plan/ingest/speckit.py:360-372`); each has aliases
  (`speckit.py:38-40`, for example `specification.md`), so the notes name the role, not the
  file. The guide now says "one file of a spec-kit workspace (the spec file; without one the
  plan file; without that the tasks file)" and the skill says "a spec-kit workspace's spec
  file, or its plan or tasks file when no spec exists". The same correction applies to the "Facts"
  paragraph above. In the step checks, the grep term `spec-kit workspaces` becomes
  `spec-kit workspace`; the expected counts stay `3` (guide) and `2` (skill).

## Evidence

Implementation on `origin/dev` at `6fdf1d6d`, 2026-12-05, all commands from the worktree root:

- Step 1 (`10b425c0`): `apps/backend/.venv/bin/python -m pytest tests/test_content_trust_routing.py -q`
  → 18 passed, exit 0. `ruff check` and `ruff format --check` on the file → exit 0.
- Step 2 (`0ae0337c`): heading at line 85, `## What you get back` at line 97; the greps gave
  `1`, `1`, `3`, `0`.
- Step 3 (`17374872`): `pytest tests/test_skills.py tests/test_well_known_agent_skills.py -q`
  → 62 passed, exit 0; the greps gave `1`, `1`, `2`, `0`.
- Step 4 (`9c97dfe1`): `sed -n 1,14p CHANGELOG.md` shows `## Unreleased`, blank line, the
  subsection, blank line, `## 0.9.8`.
- Tests section: the four-file pytest run → 83 passed, exit 0;
  `git diff origin/dev --stat -- apps tests/fixtures` → empty; `git diff origin/dev --name-only`
  → the four files, plus intent, spec and plan.
- The pre-commit hook passed on every commit. CI's lint ratchet covers changed `apps/backend`
  files only; none changed.

## Review triage

Diff review, Codex CLI (`codex exec --sandbox read-only`, reviewer contract), 2026-12-05, on
`6ff9d2ee`. Verdict: NOT READY, one confirmed finding.

- CONFIRMED, fixed (`guides/agent-handoff.md:88`, `.claude/skills/handover-to-pfactory/SKILL.md:143`):
  the notes implied the whole spec-kit workspace is scanned. The reviewer reproduced a clean
  `spec.md` with the placeholder in `plan.md`: verdict `pass`. Verified against
  `speckit.py:360-372` and `service.py:1943`; wording narrowed, see Deviations.
- Second round on `0a17f267`, NOT READY, one CONFIRMED finding, fixed: the first fix named
  `spec.md` only, but the loader also accepts `specification.md` (and aliases for the plan and
  tasks files), and the skill left out the fallback. Both notes now give the precedence by role.
  No third round: the cap is two fix rounds.
- UNVERIFIED by the reviewer: the full pytest runs (its sandbox has no writable temporary
  directory) and the pull request body. The pytest runs were repeated in the worktree after the
  fix; the body check belongs to the pull request step.
- CONFIRMED claims: the new test and both spellings, ruff, grep counts and placement, the
  changelog entry, the changed paths, flag forces `hard`.
