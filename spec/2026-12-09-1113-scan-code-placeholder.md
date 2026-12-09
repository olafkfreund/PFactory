---
status: approved
issue: 1113
intent: intent/2026-12-09-1113-scan-code-placeholder.md
---

# Spec: Nix placeholders in code no longer trip the intake injection scan

**Notation, read first.** This file writes the role tag as `&lt;system&gt;` (HTML entities) because the file itself may be ingested and scanned. Wherever text goes into a code or test file, use a real less-than and greater-than sign.

## Design

In `apps/backend/plan/detect/content_scan.py`:

1. Add a private `_CODE_SPAN_RE` that matches either a closed fenced block or an inline span. A fenced block opens with three backticks at the start of a line, followed by an info string with no backticks. It closes with three backticks alone on a line, optionally followed by trailing spaces (MULTILINE and DOTALL, non-greedy). An inline span is one backtick, then at least one character that is not a backtick or newline, then one backtick, with no backtick directly before or after it. Fences come first in the alternation.
2. Add a private `_DOTTED_ROLE_TAG_RE`, case-insensitive: a word character, a dot, the angle-bracket `system` tag (optional whitespace inside the brackets, as in today's pattern), a dot, then a word character. The tag is part of an identifier such as `packages.&lt;system&gt;.x`.
3. Add a private `_mask_code_placeholders(text)`. Inside each `_CODE_SPAN_RE` match, it replaces each `_DOTTED_ROLE_TAG_RE` match with `.SYSTEM_PLACEHOLDER.`, and leaves all other text unchanged.
4. `scan_text` runs the patterns over `_mask_code_placeholders(text)` instead of `text`. Its return value and signature do not change.
5. Update the module comment: one line saying the dot-delimited code-span form is exempt (#1113, owner decision), plus the reason.

Also:

- In `tests/test_content_trust_routing.py:94-98`, change the pinning test to the new behaviour and add the O2 cases.
- `guides/agent-handoff.md:94-96` and `.claude/skills/handover-to-pfactory/SKILL.md:145-146` now say that `packages.&lt;system&gt;.x` in a code span is accepted, that bare `&lt;system&gt;` text is still flagged, and that `${system}` remains fine.
- In `CHANGELOG.md` under `## Unreleased`, replace the existing #1113 `### Documentation` bullet, which says the scanner is unchanged, with a `### Bug Fixes` bullet describing the new rule.

## Alternatives rejected

- **Exempt any `&lt;system&gt;` inside code.** An attacker could fence a role tag. The dot rule keeps the exemption to identifier syntax.
- **Exempt the dotted form anywhere.** The owner limited it to code.
- **Docs only, no scanner change.** That is today's state, and the owner chose to change it.

## Risks

- A crafted inline span `a.&lt;system&gt;.b` would pass the role-tag check. That is the accepted cost: it is identifier-shaped and inside code. Every other injection pattern still runs over the full text, so a payload phrase next to it still flags.
- An unclosed fence or backtick is not treated as code, so it flags. That errs on the safe side.

## Verification

- O1: tests show that `[]` comes back for:
  - inline `packages.&lt;system&gt;.factory-cli`;
  - a fenced block containing `nix build .#packages.&lt;system&gt;.default`;
  - the upper-case dotted form inside an inline span.
- O2: tests show that a hit still comes back for:
  - bare `&lt;system&gt;` text;
  - an inline span holding only `&lt;system&gt;`;
  - `packages.&lt;system&gt;.x` outside backticks;
  - an unclosed fence containing the dotted form;
  - a code span holding the dotted form followed by the existing `MALICIOUS_TEXT` payload from the same test file.

  The existing `tests/test_content_trust_routing.py` tests pass.
- O3: grep the two docs and the changelog for the new sentence.
