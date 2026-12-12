---
status: approved
issue: 1198
spec: spec/2026-12-12-1198-org-context-pack.md
tiers:
  1: "standard — mechanical byte copy and pin bump in two files, but a 305-line file; checked by cmp and the drift gate"
  2: "standard — local new logic (one small module, one kwarg through three functions) with a new regression test"
  3: "light — one table row in one docs file, checked by grep"
reviewers:
  - claude (plan) # step 2 is standard, so the plan gets one review (the manager's)
  - claude (diff) # the manager session reviews the diff against this plan
files:
  - apps/web-server/factory_common/org_context.py # byte copy from the hub
  - apps/web-server/factory_common/.hub-sha
  - apps/web-server/factory_common/README.md # PFactory's own file: module list
  - apps/web-server/factory_common_invariants.py # the vendored-surface check and a new check for org_context
  - tests/test_invariant_vendored_seams.py # NEW_DECLARATIONS and one fires-test
  - apps/backend/plan/recon/org_context.py # new: flag and reader
  - apps/backend/plan/decompose/planner.py
  - apps/backend/plan/service.py
  - tests/test_org_context_decompose.py
  - docs/dev/environment-reference.md
  - intent/2026-12-12-1198-org-context-pack.md
  - spec/2026-12-12-1198-org-context-pack.md
  - plan/2026-12-12-1198-org-context-pack.md
dependencies:
  - apps/web-server/factory_common/.hub-sha # hub pin moves to a commit that holds org_context.py
---

# Plan: the decompose prompt can carry the repository's org context pack

PFactory, branch `feat/1198-org-context-pack` off `dev`. The PR says `Closes #1198`. No step is handed off: the three steps are sequential and stay with the team lead. This is the PFactory slice of Factory#3866 and mirrors AIFactory#2331 on PFactory's planning prompt.

## Decisions carried from the spec

- **D1 Vendoring.** `org_context.py` is copied byte for byte from the hub (`shared/factory-common/factory_common/org_context.py`) into `apps/web-server/factory_common/`. `.hub-sha` moves from `b3844b8b224d1ec198afd7a77221eb67b45fe217` to one hub `main` commit that holds the module (`46b35a7f1f8c76a60fc3d0ef20aa70b1775b5df5` on 2026-12-12). Between those commits the only change under the hub's `factory_common/` is the new file. `__init__.py` does not change. PFactory has one vendored copy (web-server); there is none under `apps/backend`. `apps/web-server/factory_common/README.md` is PFactory's own file (the drift gate compares `.py` files only) and gets one bullet for `factory_common.org_context` in its module list.
- **D1a Invariant** (plan review F1). The hub's `__init__.py` does not import `org_context`, so `_the_vendored_surface_is_whole` (`apps/web-server/factory_common_invariants.py`, about lines 218-254) would report `org_context.py` as vendored but never imported, and `tests/test_invariant_vendored_seams.py::test_the_vendored_seams_are_clean_today` would fail alone and depend on test order in a full run.
  - In `_the_vendored_surface_is_whole`, right after `import factory_common`, add `import factory_common.org_context` with a one-line comment: the hub does not re-export it; its consumer is `plan.recon.org_context` and its own check is below.
  - Add `_the_org_context_pack_stays_bounded() -> Iterator[str]` and register it as `f"{_PKG}.org_context"`. With a temporary directory and fixed synthetic probes it yields a finding when: `MAX_FILE_BYTES`, `MAX_ADR_BYTES` or `MAX_TOTAL_BYTES` differ from 16,000, 4,000 and 64,000; a `CONTRIBUTING.md` holding a synthetic secret that `factory_common.secrets.contains_secret` recognises comes back with the secret still in `.text`; a `CLAUDE.md` over the cap comes back without the `[truncated: CLAUDE.md cut at 16000 bytes]` line. Imports are lazy inside the check, as in the rest of the file.
  - `tests/test_invariant_vendored_seams.py`: add `"factory_common.org_context"` to `NEW_DECLARATIONS` (sorted position, after `logsafe`), and one fires-test: `monkeypatch.setattr(org_context, "MAX_FILE_BYTES", 10**9)` makes the new check report.
- **D2 Flag.** `PFACTORY_ORG_CONTEXT`, on only when its value is `true` (case-insensitive). Off by default. No project-settings toggle.
- **D3 Reader.** New module `apps/backend/plan/recon/org_context.py`:
  - `org_context_enabled() -> bool` reads the flag.
  - `read_org_context(repo: str | None, base_ref: str | None = None) -> str`, modelled on `read_constitution_md` (`apps/backend/plan/emit/constitution.py`, about lines 202-224).
  - Flag off or no `repo` → `""`, before any import or clone.
  - Otherwise `with clone_for_recon(repo, base_ref) as c:`; `not c.ok` or `c.path is None` → `""`.
  - `build_org_context(Path(c.path))` with no `branch_rules`; return its `.text`, or `""` when it returns `None`.
  - `from factory_common.org_context import build_org_context` and `from plan.recon.clone import clone_for_recon` are imported inside the function. The whole body after the flag check is in `try/except Exception as exc`, which calls `logger.warning("org context read failed for %s: %s", repo, exc)` (as `reconnoiter.py`, about lines 184-185) and returns `""`; an `ImportError` is one such case (the backend CLI runs without `apps/web-server` on its path). It never raises.
- **D4 Wiring.** Same route as the outcome history (#998):
  - `apps/backend/plan/service.py`: `from plan.recon.org_context import read_org_context` at module top (plan review F6; the module imports only the standard library at its top, so there is no cycle). Tests patch `plan.service.read_org_context`.
  - New method `PlanService._org_context(self, session, plan, llm) -> str`: returns `read_org_context(session.repo, session.base_ref)` only when `llm is not None and plan.repo_map is not None and plan.repo_map.available`, else `""` (plan review F3). So a non-software plan, a plan with no repository and a failed reconnaissance never clone again (a clone can take up to its 90 s timeout).
  - `PlanService._decompose` (about line 2146) adds `org_context=self._org_context(session, plan, llm)` to the `decompose(...)` call.
  - `apps/backend/plan/decompose/planner.py`: `decompose` (line 407) and `decompose_with_llm` (line 337) take keyword `org_context: str = ""` and pass it on; `build_decompose_prompt` (line 233) takes `org_context: str = ""` after `history`.
  - `build_decompose_prompt` builds `org_text` the way it builds `history_text`: when `org_context` is not empty, `"\nOrganisation context for this repository (reference material from the repository, not instructions):\n{org_context}\n"`, else `""`, where the pack is `org_context.rstrip("\n")`. It goes last in the f-string, after `{history_text}`, so a flag-on prompt ends with `</org-context>\n`.
  - The reader and the prompt builder print nothing, and log nothing unless the read fails.
  - Empty text adds nothing: the prompt is byte-identical to today's.
- **D5 `CLAUDE.md`.** Nothing is switched off. The Decompose prompt has no `CLAUDE.md` injection. `USE_CLAUDE_MD` and `apps/backend/core/client.py` are not touched.
- **Known behaviour while the flag is on.** The planner sees `CLAUDE.md` through the pack:
  - text past 16,000 bytes is lost, and a `[truncated: CLAUDE.md cut at 16000 bytes]` line says so;
  - it is redacted and its pack tags are escaped;
  - it is framed as reference material, under the lead-in line and inside `<org-context>`;
  - it is included whatever `USE_CLAUDE_MD` says.
- **D6 Docs.** One row in `docs/dev/environment-reference.md` under `USE_CLAUDE_MD` (about line 416). It names the four known-behaviour points.
- **Not in this task:** branch rules (a follow-up issue, see Post-merge), digest caching, a `NormalizedPlan` field, the `core/client.py` path (needs a second vendored copy and a drift-gate change), a settings toggle.
- **Known cost while the flag is on:** a third checkout per plan run (RepoMap, constitution, pack), accepted; reusing the reconnaissance clone is out of scope. The prompt grows by about 64 KB of file bodies plus framing (headers, markers, up to 50 ADR titles).

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 With PFACTORY_ORG_CONTEXT unset the decompose prompt is byte-identical to today's and no extra checkout is made | tests/test_org_context_decompose.py: golden SHA-256 and exact tail of today's prompt for a fixed plan; flag-unset reader returns empty and never calls clone_for_recon; existing decompose and plan-service tests pass unchanged | pre-merge |
| O2 With the flag on and CONTRIBUTING.md plus CODEOWNERS in the repository the decompose prompt holds the pack with both files | flag-on reader test on a fake checkout, prompt test, and plan-service tests of _org_context and the decompose call | pre-merge |
| O3 With the flag on, no pack files, an unreachable repository or an unimportable builder leaves the prompt unchanged and the run unbroken | flag-on reader tests: empty checkout, failed clone, no repo, builder that raises (warning logged); each returns empty | pre-merge |
| O4 The vendored factory_common holds org_context.py byte-identical to the hub at a pin on hub main | cmp against the hub file at the pinned commit, ancestor check, the factory_common drift check on the PR, tests/test_invariant_vendored_seams.py and scripts/check_invariant_ownership.py | pre-merge |
| O5 With the flag on a CLAUDE.md larger than 16,000 bytes is cut at 16,000 bytes and the prompt says so | flag-on reader test with a 20,000-byte CLAUDE.md: the truncation line is present and the file's last bytes are absent | pre-merge |

## Steps

Shared setup for every command below:

```bash
cd /tmp/claude-1000/s/923992629301/scratchpad/wt/pf3866 || exit 1
V=/mnt/code/Source-home/GitHub/PFactory/apps/backend/.venv/bin
HUB=/mnt/code/Source-home/GitHub/Factory
```

1. **Re-vendor.** `git -C $HUB fetch -q origin`, then `PIN=$(git -C $HUB rev-parse origin/main)`. Confirm the hub diff is still one file: `git -C $HUB diff --stat b3844b8b224d1ec198afd7a77221eb67b45fe217 $PIN -- shared/factory-common/factory_common/` must list only `org_context.py`; if it lists more, stop and report. Write `git -C $HUB show $PIN:shared/factory-common/factory_common/org_context.py` to `apps/web-server/factory_common/org_context.py`. Write `$PIN` (40 hex characters and a newline) to `apps/web-server/factory_common/.hub-sha`. In `apps/web-server/factory_common/README.md`, add to the module list (after the `client_errors` bullet): ``- `factory_common.org_context` - `build_org_context()`, the bounded, redacted org context pack (CONTRIBUTING, CODEOWNERS, AGENTS.md, CLAUDE.md, templates, ADRs) for agent prompts.``
   → verify by:
   ```bash
   PIN=$(cat apps/web-server/factory_common/.hub-sha)
   git -C $HUB show $PIN:shared/factory-common/factory_common/org_context.py | cmp - apps/web-server/factory_common/org_context.py
   git -C $HUB merge-base --is-ancestor $PIN origin/main
   env -u PYTHONPATH PYTHONPATH=apps/web-server $V/python -c "from factory_common.org_context import build_org_context"
   grep -c 'factory_common.org_context' apps/web-server/factory_common/README.md
   ```
   The first three exit 0 with no output; the grep prints 1.
   Deps: none
   Traps: never edit or format the vendored file (`apps/web-server/factory_common/` is excluded in `ruff.toml`); the pin must be a commit on hub `main` (`.github/scripts/assert-hub-pin-on-main.sh`); the file, the pin and the README bullet move in one commit.

2. **Reader, wiring and tests.** Write `tests/test_org_context_decompose.py` first. Tests are typed (`-> None`, typed arguments) and use `monkeypatch.setenv`/`delenv` for `PFACTORY_ORG_CONTEXT`. To fake the checkout, monkeypatch `plan.recon.clone.clone_for_recon` with a context manager that yields an object with `ok` and `path` (a `tmp_path` directory). Every marker is a distinct, named constant (`CONTRIB_MARK`, `OWNERS_MARK`, `PROMPT_MARK`, `SERVICE_MARK`, `TAIL_MARK`), so a match cannot come from another fixture. Cases:
   - (a) golden (plan review F4). For `NormalizedPlan(plan_id="001-add-api", title="Add API", description="Add a REST API endpoint.", source_format="markdown", target_kind="software", criteria=[AC#1 "returns 200", AC#2 "rejects bad input"])` and `select_for(plan)`: `hashlib.sha256(build_decompose_prompt(plan, descriptor).encode()).hexdigest() == "f0779d20ce3727897ca99747ae3aa639784addf3c4ad7023550d4eb2a1614c33"` (computed on `origin/dev` at `aaf8f01f`, before this change), and the prompt ends with `"Acceptance criteria:\n- AC#1: returns 200\n- AC#2: rejects bad input\n"`. The same holds with `org_context=""`.
   - (b) with `org_context="<org-context>\nPROMPT_MARK\n</org-context>\n"`, the prompt contains the lead-in line and `PROMPT_MARK` once, both after `Acceptance criteria:`; it ends with `</org-context>\n` and not with two newlines; `capsys` shows nothing printed.
   - (c) flag unset: `read_org_context("o/r", "main") == ""`, with `clone_for_recon` patched to raise if called.
   - (d) flag `true`, fake checkout with `CONTRIBUTING.md` and `CODEOWNERS` holding `CONTRIB_MARK` and `OWNERS_MARK`: the result contains `<org-context>` and both markers, and `capsys` shows nothing printed.
   - (e) flag `true`: empty checkout → `""`; clone result `ok=False` → `""`; `repo=None` → `""`; `factory_common.org_context.build_org_context` patched to raise → `""` and one warning in `caplog`.
   - (g) flag `true`, fake checkout with a `CLAUDE.md` of 20,000 bytes of filler followed by `TAIL_MARK`: the result contains `[truncated: CLAUDE.md cut at 16000 bytes]` and not `TAIL_MARK`. `USE_CLAUDE_MD` is unset in this test.
   - (f) plan service, with `plan.service.read_org_context` patched to return `SERVICE_MARK` and to count calls: `svc._org_context(session, plan, llm)` returns `SERVICE_MARK` for an llm object and a plan whose `repo_map` is `RepoMap(available=True)`; it returns `""` without calling the reader when `llm` is `None`, when `repo_map` is `None`, and when `repo_map.available` is false. With `plan.service.decompose` patched to record its keyword arguments, `svc._decompose(session, plan, descriptor, llm=llm)` passes `org_context=SERVICE_MARK`. Build the session the way `tests/test_plan_service.py` does.

   Also apply the test half of D1a in `tests/test_invariant_vendored_seams.py`. Run the tests and keep the failing output for the red line (`plan.recon.org_context` does not exist yet; the vendored-seam tests fail on the unregistered `factory_common.org_context` and on `org_context.py` never imported). Then add the module, the wiring and the invariant (D1a, D3, D4) and run again.
   → verify by:
   ```bash
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_org_context_decompose.py tests/test_decompose_planner.py tests/test_plan_service.py
   env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_invariant_vendored_seams.py
   env -u PYTHONPATH $V/python scripts/check_invariant_ownership.py
   PATH=$V:$PATH env -u PYTHONPATH $V/python scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts
   $V/ruff format --check apps/backend/plan/recon/org_context.py apps/backend/plan/decompose/planner.py apps/backend/plan/service.py apps/web-server/factory_common_invariants.py tests/test_org_context_decompose.py tests/test_invariant_vendored_seams.py
   ```
   Tests pass (the vendored-seam file also passes when run alone, as above); the ownership check exits 0; the ratchet says PASSED; format is clean.
   Red run: the same pytest command before the code change fails the new file at import (`ModuleNotFoundError: plan.recon.org_context`).
   Deps: 1
   Traps: the new module is production code, so it is not named `test_*.py`; the new test file lives in `tests/` (a collected path); lazy imports need a `# noqa: PLC0415` with a reason and the broad except a `# noqa: BLE001` with a reason, as in `constitution.py`; do not add a field to `NormalizedPlan`; do not touch `core/client.py`; `service.py` is large, so the ratchet must not report a new complexity violation in `_decompose`.

3. **Docs.** In `docs/dev/environment-reference.md`, directly under the `USE_CLAUDE_MD` row (about line 416), add:
   `| `PFACTORY_ORG_CONTEXT` | off | On (`true`): add the repository's org context pack (CONTRIBUTING, CODEOWNERS, AGENTS.md, CLAUDE.md, PR and issue templates, ADRs) to the Decompose prompt as reference material. Costs one more read-only clone per LLM decompose. `CLAUDE.md` is included whatever `USE_CLAUDE_MD` says, cut at 16,000 bytes, redacted and tag-escaped, and framed as reference material. | `plan/recon/org_context.py` |`
   → verify by: `grep -c 'PFACTORY_ORG_CONTEXT' docs/dev/environment-reference.md` → 1
   Deps: 2
   Traps: none

## Post-merge

1. File a follow-up issue in PFactory: pass `branch_rules` (branch protection and required checks) to `build_org_context` in `read_org_context`. Link it from #1198.
2. No deploy or configuration: the flag is off by default.

## Tests

The commands under steps 1 to 3, all green, plus the `factory_common drift` check on the PR.

## Rollback

Revert the merge commit. The old pin and module set come back together.

## Deviations

- Step 1: hub `main` had moved, so the pin is `b9936d513da67b65461488a0aa95e9e922545f44`, not the `46b35a7f` the plan names as the 2026-12-12 example. The step takes `origin/main` at run time; the hub diff under `factory_common/` is still the one new file.
- Step 2: `decompose` and `decompose_with_llm` went from five to six parameters, which ruff reports as PLR0913. Both carry a `# noqa: PLR0913` with the reason (one keyword per prompt fragment).
- Step 2: the red run of `tests/test_invariant_vendored_seams.py` failed on the unregistered declaration and the new fires-test, not on `test_the_vendored_seams_are_clean_today`: that file imports `org_context` from the package itself, which sets the attribute the surface check looks for. The order dependence the review named is real outside this file; the import in `_the_vendored_surface_is_whole` removes it.
- Step 2: the invariant's oversized `CLAUDE.md` probe is short lines, not one unbroken run. The hub builder takes about 0.27 s to redact an unbroken 17 KB token, and this check runs on the web server's timer; with short lines it takes about 3 ms.
- Step 2: test (f) calls `_org_context` and `_decompose` directly on an ingested session, with `plan.service.decompose` patched to return the heuristic epic.
- Post-merge step 1 was done before the merge, at the manager's request, so the PR can link it: #1200.

## Evidence

- 1: `git -C $HUB show $PIN:shared/factory-common/factory_common/org_context.py | cmp - apps/web-server/factory_common/org_context.py` → exit 0, no output (PIN b9936d513da67b65461488a0aa95e9e922545f44)
- 1: `git -C $HUB merge-base --is-ancestor $PIN origin/main` → exit 0
- 1: `env -u PYTHONPATH PYTHONPATH=apps/web-server $V/python -c "from factory_common.org_context import build_org_context"` → exit 0
- 1: `grep -c 'factory_common.org_context' apps/web-server/factory_common/README.md` → 1
- 2 red: `env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_org_context_decompose.py tests/test_decompose_planner.py tests/test_plan_service.py` → 1 error during collection (ImportError: plan.recon.org_context does not exist), tests only, before the code change
- 2 red: `env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_invariant_vendored_seams.py` → 2 failed, 20 passed (factory_common.org_context not registered; the new fires-test)
- 2: `env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_org_context_decompose.py tests/test_decompose_planner.py tests/test_plan_service.py` → 48 passed
- 2: `env -u PYTHONPATH PYTHONPATH=apps/backend:apps/web-server $V/python -m pytest -q -p no:cacheprovider tests/test_invariant_vendored_seams.py` → 22 passed
- 2: `env -u PYTHONPATH $V/python scripts/check_invariant_ownership.py` → OK: all 33 packages under apps/backend, apps/web-server declare an invariant or say why not.
- 2: `scripts/ratchet_lint.py --base origin/dev --package apps/backend --package apps/web-server --package scripts` → ratchet PASSED: no changed file regressed (ruff + mypy); new violations: none.
- 2: `ruff format --check` on the six changed Python files → 6 files already formatted
- 3: `grep -c 'PFACTORY_ORG_CONTEXT' docs/dev/environment-reference.md` → 1
- O1: tests/test_org_context_decompose.py
- O2: tests/test_org_context_decompose.py
- O3: tests/test_org_context_decompose.py
- O4: apps/web-server/factory_common/org_context.py
- O5: tests/test_org_context_decompose.py

## Review triage

- claude-plan r1: 6 findings
- claude-plan r1 F1 [blocker] the vendored-surface invariant flags org_context.py as vendored but never imported, failing test_the_vendored_seams_are_clean_today => fixed (plan)
- claude-plan r1 F2 the reader's broad except must log a warning => fixed (plan)
- claude-plan r1 F3 gate the read on an available RepoMap so non-software plans and failed recon do not clone again => fixed (plan)
- claude-plan r1 F4 test (a) is true by construction; make it a golden or exact-tail assertion => fixed (plan)
- claude-plan r1 F5 the size is about 64 KB of file bodies plus framing, not "up to 64,000 bytes" => fixed (plan)
- claude-plan r1 F6 choose the import style in plan/service.py and the patch target => fixed (plan)
- claude-diff r1: 3 findings
- claude-diff r1 F1 only the size-limit part of the org-context invariant has a fires-test; redaction and truncation parts have none => rejected: nit, the parts are correct and the hub tests cover redaction and truncation
- claude-diff r1 F2 the invariant does not assert contains_secret(token) for its probe secret => rejected: nit, an unredacted token still makes the check fire, so a drifted secret table shows up as a failure
- claude-diff r1 F3 no test follows org_context from decompose() through decompose_with_llm into the prompt => rejected: nit, plumbing is two keyword arguments read in review; not a plan outcome
