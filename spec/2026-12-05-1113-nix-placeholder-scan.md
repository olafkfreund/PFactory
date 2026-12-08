---
status: approved
issue: 1113
intent: intent/2026-12-05-1113-nix-placeholder-scan.md
---

# Spec: document and pin the angle-bracket `system` scan match

Notation: `&lt;system&gt;` in this file means the word `system` between a real less-than and
greater-than sign. The literal is not written here because this file may be ingested and scanned.

## Design

Documentation and one test. No production code changes.

### 1. Test that pins the behaviour

`tests/test_content_trust_routing.py`, directly after `test_scan_text_flags_injection_payloads`
(line 87), add one test:

- `scan_text` on the inline-code string `packages.&lt;system&gt;.factory-cli` (with its
  backticks) returns a non-empty list;
- `scan_text` on the same string with `${system}` returns `[]`.

It uses the already imported `scan_text`. It fails if the pattern is ever relaxed or the house
spelling ever starts to match, so a later scanner change has to touch this test on purpose.

### 2. Note in the agent guide

`guides/agent-handoff.md`: a short section before `## What you get back` (line 85). It says:

- the scan runs on untrusted intake only: GitHub issue and discussion bodies, spec-kit
  workspaces, and approved intent/spec/plan artifacts sent to `ingest-approved`; text an agent
  sends through `plan_ingest` is trusted and is not scanned;
- a match flags the plan and forces the hard tier, so a human has to review it;
- the literal `&lt;system&gt;` matches even inside a code span, which catches the Nix placeholder
  `packages.&lt;system&gt;.x`; write `${system}` in intent, spec and plan files.

### 3. Note in the handover skill

`.claude/skills/handover-to-pfactory/SKILL.md`: one bullet in `## Notes` (line 136) with the same
three facts in short form.

### 4. Changelog

`CHANGELOG.md`: one line under `## Unreleased`, in a `### Documentation` subsection (the heading
the file already uses for documentation-only entries).

### Where the scout's scope did not match the repo

- `guides/agent-handoff.md` and the handover skill do not describe `ingest-approved` today. They
  are still the right homes: they are the two agent-facing documents about handing a plan to
  PFactory, and no other document in this repo mentions the scan. The note therefore names the
  scanned channels itself.
- `docs/security/untrusted-content-threat-model.md` does not exist in PFactory. It is in the
  Factory repo. A line there is a separate change in another repo and is not part of this work.

### Fixtures

`tests/fixtures/factory_artifacts/3865/{spec,plan}.md` stay as they are. Checked on
`origin/dev` at `6fdf1d6d`:

- they are read by `tests/test_ingest_approved.py` (line 25) and `tests/test_ingest_artifacts.py`
  (line 9); `tests/test_mcp_stdio_proxy.py` uses only the slug string;
- `scan_text` flags the spec and plan fixtures, not the intent fixture;
- no test relies on that: with the placeholder replaced by `${system}` in a scratch run, all 59
  tests in those three files still passed. The only verdict assertion on the unmodified fixtures
  is `!= "skipped"` (`tests/test_ingest_approved.py:92`).

## Alternatives rejected

- **Exempt a dot-delimited `&lt;system&gt;` inside code spans in the scanner.** This is the
  owner's open decision on a security control. It also needs a Markdown-aware scan, and the
  pattern list is kept in step with AIFactory's `ContentSanitizer.INJECTION_PATTERNS`.
- **Reword the 3865 fixtures to `${system}`.** They are copies of real approved artifacts, and
  rewording them would hide the only real-world example of the match.
- **A full `ingest-approved` guide.** Not asked for; the changelog entry for 0.9.4 is the
  existing description.
- **An end-to-end test through `PlanService`.** `test_injection_scan_routes_hard` and
  `test_flagged_issue_body_lands_in_human_review` already cover flag-to-hard-tier; only the
  pattern-level fact is unpinned.

## Risks

- The new test will fail when the owner later chooses to change the scanner. That is intended:
  the change must then update the test and the two notes.
- The notes can drift from the scanner. The test sits next to the documented claim and keeps the
  core fact checked.
- Merge conflicts on `CHANGELOG.md` under `## Unreleased` with other pull requests of this wave.
  They are one-line conflicts.

## Verification

- From the repo root: `apps/backend/.venv/bin/python -m pytest tests/test_content_trust_routing.py -q`
  passes, including the new test.
- `apps/backend/.venv/bin/python -m pytest tests/test_skills.py tests/test_well_known_agent_skills.py -q`
  passes (they validate the skill file).
- `git diff origin/dev --stat` shows no change under `apps/` and none under `tests/fixtures/`.
