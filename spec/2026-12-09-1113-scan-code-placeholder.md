---
status: approved
issue: 1113
intent: intent/2026-12-09-1113-scan-code-placeholder.md
---

# Spec: Nix placeholders in code no longer trip the intake injection scan

**Notation, read first.** This file writes the role tag as `&lt;system&gt;` (HTML entities) because the file itself may be ingested and scanned. Wherever text goes into a code or test file, use a real less-than and greater-than sign.

## Design

In `apps/backend/plan/detect/content_scan.py`:

1. Find closed fenced blocks in **one linear pass over the lines**, never with a regex that scans ahead. CommonMark fence rules apply:
   - An opener is a line with up to 3 spaces of indent, optional blockquote markers (`>`), then 3 or more backticks or tildes. A backtick opener's info string has no backtick.
   - A closer is a later line with the same prefix shape, the same character, at least as many characters, and nothing after them but spaces or tabs.
   - Lines between an opener and its closer are the fence body. A fence with no closer is not code, so nothing in it is masked.
   - Lines indented 4 or more spaces are never fence lines.
   - The blockquote depth (the number of `>` markers) is part of the prefix. A closer must have the opener's depth. A body line with fewer `>` than the opener ends the blockquote, and with it the fence, unclosed.
   - **Accepted limits** (owner pre-approval, 2026-12-09): fences inside list items and raw HTML blocks are not modelled, because that would need a full Markdown parser. Only the ASCII dotted form can be masked by mistake there. The scan never misses anything else.
2. On lines outside fences, an inline span counts only when it is **one token**: a backtick, then 1 or more characters that are neither a backtick nor whitespace, then a backtick. No backtick or backslash may come directly before it, and no backtick directly after it. A span with spaces in it is never masked.
3. The dotted tag (`_DOTTED_ROLE_TAG_RE`): an ASCII word character, a dot, the angle-bracket `system` tag (optional whitespace inside, as in today's pattern), a dot, then an ASCII word character (`re.ASCII`, case-insensitive). In fence bodies and one-token spans, each match is replaced with `.SYSTEM_PLACEHOLDER.`. Nothing else is changed.
4. The work is linear in the input size. A test pins it: 13,000 unclosed fence openers and a 1 MB input each scan in well under a second.
5. `scan_text` runs the patterns over `_mask_code_placeholders(text)` instead of `text`. Its return value and signature do not change.
6. Update the module comment: one line saying the dot-delimited code-span form is exempt (#1113, owner decision), plus the reason.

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
