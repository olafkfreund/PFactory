---
status: approved
issue: 1135
intent: intent/2026-12-05-1135-compliance-lens-false-signals.md
---

# Spec: compliance lens must not read "error message" or "regex matching" as personal data

## Design

One code file changes, `apps/backend/plan/review/lenses/compliance.py`, and only the two signal
patterns at lines 69-76. Tests go in `tests/test_compliance_lens.py`.

Both patterns are module constants used in four places in the same file and nowhere else as names:

- the finding rules `profiling` (line 277) and `user-contact` (line 291);
- `detect_data_classes` (lines 349-350), which `apps/backend/plan/emit/compliance_block.py:77`
  calls for the emitted `data_classes`;
- `processes_personal_data` (line 365), which the readiness check `jurisdictions-declared`
  imports (`apps/backend/plan/review/readiness/checks.py:971-974`);
- `is_social` in `ComplianceLens.evaluate` (line 500), which makes the age finding high and
  blocking.

So narrowing the two constants fixes every symptom in the issue with no second edit.

### `_PROFILING_RE` (lines 69-72)

Remove the bare alternative `match(?:ing|es|ed)?`. Replace it with forms that name people or an
algorithm. Everything else stays.

```python
_PROFILING_RE = re.compile(
    r"(?i)\b(matchmaking|matching\s+algorithms?|"
    r"match(?:ing|es|ed)?\s+(?:with\s+)?(?:other\s+)?(?:users|people|friends|members)|"
    r"(?:their|your)\s+matches|recommend\w*|suggest(?:ed|ions?)?\s+"
    r"(?:people|friends|users)|personali[sz]\w+|ranking\s+algorithm)\b"
)
```

### `_CONTACT_RE` (lines 73-76)

Remove the bare alternative `messag(?:es?|ing)`. Replace it with forms that say users message
each other. Everything else stays.

```python
_CONTACT_RE = re.compile(
    r"(?i)\b(chat|direct\s+messages?|dms?|(?:in[\s-]app|private)\s+messag(?:es?|ing)|"
    r"messag(?:es?|ing)\s+(?:to\s+)?(?:each\s+other|other\s+users|friends)|"
    r"messages\s+between\s+(?:users|people|friends|members)|messaging\s+(?:apps?|features?)|"
    r"user[\s-]to[\s-]user|connect\s+with|friend\s+requests?|contact\s+(?:other\s+)?users)\b"
)
```

Both patterns keep the `\b(...)\b` wrapper, so every alternative must end in a whole word: a final
stem cannot match its inflected form (the #800 trap described at lines 82-91 of the same file).
That is why the new alternatives spell out `algorithms?`, `apps?` and `features?`.

### Behaviour table

Checked against a prototype of both patterns on 2026-12-05.

| Phrase | Contact | Profiling |
| ------ | ------- | --------- |
| prints an error message | no | no |
| error messages are written to stderr | no | no |
| commit message | no | no |
| the output matches the spec | no | no |
| regex matching | no | no |
| pattern matching | no | no |
| matched with the expected output | no | no |
| direct messages | yes | no |
| in-app messaging | yes | no |
| private messages | yes | no |
| messages between users | yes | no |
| users can message each other | yes | no |
| send messages to friends | yes | no |
| a messaging app | yes | no |
| matching algorithm | no | yes |
| matches users / matched with other people | no | yes |
| matchmaking | no | yes |
| chat with their matches | yes | yes |

The existing `SOCIAL_SPEC` in `tests/test_compliance_lens.py` ("suggested friends via a matching
algorithm, and chat with their matches") still triggers both signals.

## Alternatives rejected

- **Keep the bare words and add an exclusion list** ("error message", "regex matching", ...). The
  list never ends: "commit message", "log message", "string matching", "matches the schema".
  Requiring user context fails safe for technical text instead.
- **Negative lookbehind for technical qualifiers** (`(?<!error\s)message`). Same endless list,
  and Python lookbehind needs fixed width.
- **Gate `processes_personal_data` on `_PERSONAL_RE` only.** That changes the documented rule
  that location, matching and contact imply personal data on their own, and affects plans this
  issue does not concern.
- **Bare `matched with`** as a profiling signal. Rejected because "matched with the expected
  output" is ordinary test wording; the pattern requires a people word after it.
- **Also narrowing `accounts?`, `profiles?`, `geo\w*`, `chat`, `connect with`.** Real misfires,
  but outside this issue and other teams are editing nearby code.

## Risks

- **Missed real signals.** A social plan that only says "users can send messages" or "we match
  buyers to sellers", with no other signal, no longer trips contact or profiling. In practice
  such plans also say "profile", "account", "chat" or "sign up", which still mark them as
  personal data; only the specific contact or profiling finding could be missed. Accepted: the
  issue asks for a user-context qualifier.
- **Remaining false positives.** "pattern matching algorithm" and "patterns and their matches"
  still trip profiling, because `matching algorithm` and `their matches` are kept as signals for
  real social plans. Not blocking by themselves (profiling is medium), but they still mark the
  plan as personal data. Recorded, not fixed here.
- No host, cluster or data risk: pure text heuristics, no schema or contract change.

## Verification

- New parametrized test: "prints an error message", "the output matches the spec", "regex
  matching", "pattern matching" each give `processes_personal_data` False and
  `detect_data_classes` `[]`.
- New end-to-end test: a word-frequency CLI plan containing all four phrases yields no findings
  and score 1.0. On the current code the same plan yields five findings (reproduced).
- New positive test: "direct messages", "in-app messaging" signal `user-contact`; "matching
  algorithm" signals `profiling`.
- All existing tests in `tests/test_compliance_lens.py` and `tests/test_compliance_contract.py`
  pass unchanged (83 pass on `origin/dev` before the change).
- Repo pre-commit hooks pass.
