# factory_common (vendored from the Factory hub)

This package is a **byte-identical vendored copy** of the canonical
`shared/factory-common/factory_common/` layer in the
[Factory hub](https://github.com/olafkfreund/Factory) - the single source of
truth for the fleet's deduped, stdlib-only utility primitives (epic Factory#154,
issue Factory#161):

- `factory_common.logsafe` - `sanitize_log()`, the CWE-117 / `py/log-injection`
  fix: escapes CR/LF and control characters in a value before it reaches a log
  message, so untrusted input cannot forge a log record.
- `factory_common.secrets` - the canonical secret-pattern table + `redact()` /
  `scan()` / `contains_secret()`.
- `factory_common.http` - the Cloudflare-friendly typed `urllib` JSON client.
- `factory_common.url_safety` - `assert_safe_outbound_url()`, the one SSRF guard
  for outbound URLs this server fetches on a caller's behalf, plus
  `build_no_redirect_opener()`.
- `factory_common.client_errors` - `InputRejectedError`, the exception
  `assert_safe_outbound_url` raises. It subclasses `ValueError`, so every
  existing `except ValueError` around a guard call keeps catching it.
- `factory_common.org_context` - `build_org_context()`, the bounded, redacted org context
  pack (CONTRIBUTING, CODEOWNERS, AGENTS.md, CLAUDE.md, templates, ADRs) for agent prompts.

It sits beside `server/` rather than inside it because the modules use absolute
imports (`from factory_common.http import ...`), so the package must be
top-level. `apps/web-server` is already the import root - it is the Dockerfile's
`WORKDIR` and `server.main:app` is how the app is launched - so
`from factory_common.logsafe import sanitize_log` resolves without any path
juggling.

## Why vendored (not pip-installed)

The fleet vendors shared layers byte-for-byte behind a drift gate rather than
publishing a package, exactly as AIFactory already does at
`apps/backend/factory_common/` and as this repo already does for the
factory-github provider layer (`apps/backend/runners/github/`), the artifact
store and the cost router. This keeps CI and the coder pod dependency-free (the
layer is stdlib-only and importable anywhere) while a gate guarantees the copy
cannot silently drift from the hub.

## Do not edit here

These files are owned by the hub. To change the behaviour, land the change in
`shared/factory-common/` in the Factory hub first, then re-vendor here and bump
`.hub-sha` to the new hub commit. They are excluded from `ruff.toml` for the
same reason every other vendored copy in this repo is: the hub formats at width
100, PFactory's local formatter would reformat them, and that silently breaks
the byte-exactness this directory's whole contract rests on (Factory#400).

## Pinned hub commit

See `.hub-sha`. Enforced byte-exact by
`.github/workflows/factory-common-drift.yml`, which ships in the same pull
request as this directory - a vendored copy with no gate carries the appearance
of a contract that nothing keeps (Factory#397 / Factory#400).

## Consumers in this repo

`sanitize_log` is applied to untrusted values interpolated into log messages
across `apps/web-server/server/` (routes, services, websockets, rmux), and via
`server/error_ref.py` for failures whose detail must not reach the client - see
`apps/web-server/tests/test_logsafe_vendored.py` and
`apps/web-server/tests/test_error_ref.py` for the behaviour locks.

`assert_safe_outbound_url` guards every outbound URL the web-server builds from
caller-supplied input: the Ollama probes and pulls (`server/routes/git.py`,
`server/services/ollama_utils.py`), the LLM-provider and API-profile probes
(`server/routes/settings.py`), the MCP health probe's `assert_safe_probe_url`
adapter (`server/routes/git.py`), and the per-project `gitBaseUrl`
(`server/services/git_base_url.py`). PFactory#612 deleted the forked copy at
`server/services/url_safety.py` that those call sites used to import: two
modules with one public API, only one of them gated, is how the two drift. See
`tests/test_url_safety_guard.py` and `tests/test_git_provider_base_url_guard.py`.
