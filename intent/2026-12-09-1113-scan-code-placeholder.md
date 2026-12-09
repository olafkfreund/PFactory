---
status: approved
issue: 1113
author: olafkfreund
---

# Intent: Nix placeholders in code no longer trip the intake injection scan

**Notation, read first.** This file writes the role tag as `&lt;system&gt;` (HTML entities) because the file itself may be ingested and scanned. Wherever text goes into a code or test file, use a real less-than and greater-than sign.

## Problem

The intake injection scan (`apps/backend/plan/detect/content_scan.py`) flags any `&lt;system&gt;` as a prompt-role tag, even the Nix flake placeholder `packages.&lt;system&gt;.x` inside a code span. A flag forces the hard tier and a human waiver, so every Nix-flavoured plan needs one. #1163 documented the behaviour and the `${system}` workaround, and left the scanner change as an owner decision.

## Proposed outcome

- **O1.** A role tag written as part of a dotted identifier (`.&lt;system&gt;.`) inside an inline code span or a fenced code block is not an injection hit.
- **O2.** Every other `&lt;system&gt;` still flags: bare text, inside code but not between dots, between dots outside code, or in an unclosed fence. All other patterns behave as today.
- **O3.** The agent handoff guide, the handover skill and the changelog say what the scan now accepts.

## Affected users and systems

PFactory intake for untrusted content (GitHub issue and discussion bodies, spec-kit files, `ingest-approved` artifacts). This is a security control.

## Constraints

- **Owner decision, 2026-12-09:** narrow exemption only, inside code spans only, for the dot-delimited form only.
- Keep `scan_text` pure and stdlib-only.
- AIFactory's sanitizer is not changed. It strips rather than flags.

## Open questions

None.
