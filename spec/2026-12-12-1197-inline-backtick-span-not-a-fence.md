---
status: approved
issue: 1197
intent: intent/2026-12-12-1197-inline-backtick-span-not-a-fence.md
---

# Spec: a one-line triple-backtick code span does not open a code fence

## Design

One rule added to `_fenced` in `apps/backend/plan/ingest/artifacts.py` (about lines 20-42): outside a fence, a line that starts with three or more backticks opens a fence only when the rest of that line contains no backtick. This is CommonMark's rule for a backtick fence's info string. A tilde opener is unchanged (its info string may contain backticks).

```python
if not opening:
    # CommonMark: a backtick fence's info string has no backtick, so
    # "```a``` then b" is a code span, not a fence (#1197).
    opens = bool(match) and not (match.group(1)[0] == "`" and "`" in match.group(2))
    opening = match.group(1) if opens else ""
    marks.append(opens)
```

The closing branch is untouched: a fence still closes only on a line of the same character, at least as long, with nothing after it. `_section` and the steps loop in `ingest_artifacts` both call `_fenced`, so the one change fixes both symptoms. The docstring of `_fenced` gains the rule in one sentence.

`apps/backend/plan/detect/content_scan.py` already applies the same rule in `_mask_code_placeholders` (`if marker[0] != "`" or "`" not in info`); the two now agree.

## Alternatives rejected

- Share one fence parser between `artifacts.py` and `content_scan.py`: the scan also tracks block-quote depth and rebuilds the text, so a shared helper would be a refactor of both; the bug needs one condition.
- Revert the `not fenced` check that #1193 added to the steps loop: it would bring back numbered lines inside real fences being parsed as steps, and it would not fix the older failure before `## Steps`.
- Treat an unclosed fence as closed at the next heading: a guess about malformed input, not the reported bug.

## Risks

- A plan that relied on a line like `` ```x``` `` opening a fence: not valid Markdown, and such a "fence" could never close on a normal closing line that the author intended as inline code.
- Other malformed fences (never closed) still hide the rest of the document, as today.

## Verification

- O1: a test with `"## Steps\n1. First\n   ```a``` then b\n2. Second\n3. Third\n"` asserts the child titles are `["First", "Second", "Third"]` and that the span line stays in the first child's body. It fails before the change (titles are `["First"]`).
- O2: a test with a paragraph `` ```make test``` is the check for every step. `` before `## Steps` asserts the child titles are `["First", "Second"]`. It fails before the change (`ArtifactIngestError: plan needs numbered steps`).
- O3: the existing `test_numbered_lines_inside_a_fence_are_not_steps` and `test_steps_keep_preamble_wrapping_and_code_headings` stay green, and the former gains one case, a tilde fence whose info string contains backticks (`` ~~~ `x` ``), which must still open a fence. `tests/test_ingest_approved.py` and the real fixture triples (`test_real_triples`) stay green.
