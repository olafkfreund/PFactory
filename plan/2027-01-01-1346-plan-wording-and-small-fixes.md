---
status: approved
issue: 1346
tiers:
  1: "standard — changes which test lanes a build gets, with a table of plan sentences"
  2: "standard — test command per language, with contract tests"
  3: "standard — Markdown round trip in four places, with tests"
  4: "light — one path insert and one start test"
  5: "light — a test fixture and one CI line, carried over from AIFactory#2651"
  6: "light — changelog lines"
reviewers:
  - codex (diff)
files:
  - plan/2027-01-01-1346-plan-wording-and-small-fixes.md
  - apps/backend/plan/emit/language_profile.py
  - apps/backend/plan/emit/tfactory_block.py
  - apps/backend/plan/emit/verification.py
  - apps/backend/plan/emit/environment_block.py
  - apps/backend/plan/emit/tier_profile.py
  - apps/backend/plan/synthesize/testing_strategy.py
  - apps/backend/plan/emit/docs/speckit_render.py
  - apps/backend/plan/ingest/artifacts.py
  - apps/backend/plan/stage_machine.py
  - apps/backend/spec_sources.py
  - apps/frontend-web/src/components/planning/PipelinePanel.tsx
  - apps/web-server/server/__init__.py
  - tests/test_tfactory_block.py
  - tests/test_verification.py
  - tests/test_tier_profile.py
  - tests/test_criterion_blocks.py
  - tests/test_ingest_artifacts.py
  - tests/test_server_start.py
  - apps/frontend-web/src/components/planning/__tests__/PipelinePanel.test.tsx
  - tests/rmux/test_bridge.py
  - .github/workflows/ci.yml
  - CHANGELOG.md
dependencies: []
---

# Plan: plan wording, test language and three small fixes (#1346, #1354, #1359, #1350, #1342)

## Why

- #1346: `tfactory_block.py` looks for words as substrings. "next" (in "the next check") adds the browser lane and
  counts as Node; "rest" (in "restarted", "interest") adds the API lane.
- #1354: `verification.py` `_test_command` only knows Go, Rust and Node, so Swift and Kotlin testing and CI subtasks say
  `pytest` and are granted pytest, ruff and uv. `tier_profile.py` adds lanes the language description does not have.
  For Java, a testing or CI child alone makes the plan Python (`tfactory_block.py:111`), although TFactory runs Java
  unit tests through Maven or Gradle (TFactory#1321 / PR #1333, `frameworks/maven` on `dev`).
- #1359: a criterion with line breaks is written into a table cell, under a task, and through the staged artifacts
  without handling the later lines.
- #1350: `server/routes/auto_fix.py:31` imports `client_errors` from `apps/backend`; only the container sets that path.
  Reproduced. The README start command (`python -m server.main`) has the same fault as `just backend`.
- #1342: same test and fixture as AIFactory#2651. The `TestClient` is not entered, so each request gets its own event
  loop and they share one `asyncio.Lock`; a release from another thread can leave a loop asleep for ever.

## Proposed outcome

- O1. "next" and "rest" as English words add no lane; real web and API plans keep theirs.
- O2. Swift, Kotlin and Java subtasks and granted commands do not ask for pytest; tiers add only lanes the language has.
- O3. A criterion keeps its line breaks in the four places.
- O4. The server starts on a clean copy without `PYTHONPATH`.
- O5. The attach race test cannot hang this way, and any hang in the rmux job ends in a minute with stacks.

## Design

- Framework names (react, reactjs, vue, vuejs, svelte, sveltekit, express, expressjs, jest, vitest, npm, node, nodejs,
  next.js, nextjs, api, apis, openapi, restful) match as whole words, through one helper in `language_profile.py`.
  Bare "next" and "rest" are dropped; `REST` counts only in capitals. Ordinary words (frontend, browser, endpoint,
  database, docker...) keep substring matching, so plurals still count. The Node-only page list in `build_tfactory`
  becomes the same as the general one and is deleted. `derive_required_commands` uses the helper for jest/npm/node/vitest.
- Test command: Swift and Kotlin take the unit lane command of their language description; the granted tool is its first
  word.
- Java gets a `java` entry in `UNIT_ONLY_LANGUAGES`, the mechanism Go and Rust use: language `java`, lanes `unit`,
  framework `maven` (TFactory's planner pins `java, maven, unit`, also for Gradle builds), command `mvn test`, tool
  `mvn`, proof `mvn --version`. A plan that names Gradle gets command `gradle test`, tool `gradle` and
  `system_packages: [gradle]`; the framework stays `maven`. Subtasks, granted tools, tiers and the environment follow
  from the entry. "A Java service/app/..." and "written in Java" decide the language like the other names do.
- A Java plan that names Jest or vitest (a frontend) keeps the `tfactory` block it gets today (jest, its api and browser
  lanes). Its subtasks run `mvn test && npm test` (or `gradle test && npm test`) and it is granted both.
- Tiers add a lane to a described language only if the description marks it available (Kotlin keeps api and mutation).
- Criteria: `<br>` in the table cell; indent later lines under the list item in `speckit_render.py` and
  `stage_machine.py`; `_bullets` keeps the lines after a blank line; `whitespace-pre-wrap` in both previews.
- Server: `server/__init__.py` puts `apps/backend` on `sys.path`, so every way of starting works.
  Rejected: `PYTHONPATH` in the Justfile only (the README command stays broken).
- Race test: enter the `TestClient`; `--timeout=60 --timeout-method=thread` on the rmux job.

Rejected: whole-word matching for every search word (would lose "databases", "dockerized").

Known limits, not changed here: as for Go and Rust, a Java plan without Jest has only the unit lane, so a web page in
it no longer gets the `browser` lane it gets today (TFactory has only a unit lane for Java). A Java plan with Jest has
one language in its `tfactory` block, so TFactory does not plan Java tests for it. "a Kubernetes node" still counts as
Node.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 | sentence table in `test_tfactory_block.py`: lanes per sentence | pre-merge |
| O2 | Swift, Kotlin, Java contracts at each tier: commands, granted tools, lanes | pre-merge |
| O3 | block criterion through table, tasks and stage write + read back; check of the panel | pre-merge |
| O4 | test imports `server.main` in a new process without `PYTHONPATH` | pre-merge |
| O5 | race test repeated with forced thread switching: hangs before, passes after | pre-merge |

## Steps

1. Whole-word matching (#1346) → verify by the sentence table
   Deps: none
   Traps: must keep lanes: "a Next.js app", "nextjs dashboard", "a React frontend", "a REST API", "a RESTful service",
   "Express endpoints", "an OpenAPI schema", "a FastAPI service". Must add none: "the next ok check", "go to the next
   page", "the service is restarted", "of interest", "the rest of the file", "capital letters", "the value is expressed"
   Skills: none
2. Test command and tier lanes (#1354) → verify by the Swift/Kotlin/Java contracts
   Deps: 1
   Traps: Go, Rust, Node and Python contracts stay as they are; no pytest anywhere in a Java contract (subtasks, granted
   tools, `tfactory`, environment), with and without testing/CI children; Gradle only when named; Java with Jest keeps
   its block; "JavaScript" must not read as Java; check the contract schema accepts `java`
   Skills: none
3. Line breaks (#1359) → verify by the round trip
   Deps: none
   Traps: one-line criteria and wrapped lines must not change; `→ verify` must not land inside an example block
   Skills: none
4. Server path (#1350) → verify by the start test
   Deps: none
   Traps: run the test with a temp HOME
   Skills: none
5. Race test and CI limit (#1342) → verify by repeats with `sys.setswitchinterval(1e-6)`, at most 8 workers
   Deps: none
   Traps: check the rmux job installs `pytest-timeout`
   Skills: none
6. CHANGELOG under Unreleased
   Deps: 1-5
   Traps: none
   Skills: none

## Tests

The test files above plus `tests/rmux/`, ratchet lint, ruff check and format. Frontend: type check and the planning
tests if `node_modules` is available.

## Rollback

Revert the merge commit.

## Deviations

- `environment_block.py` also changes: a Gradle-built Java plan gets `gradle` from the granted tools, the contract's
  only record of it.
- A new panel test, `PipelinePanel.test.tsx`.
- `ingest/artifacts.py` also removes a section's common indent. Reading back a staged artifact was worse than the issue
  says: `stage_machine._literal` indents every section, so all criteria came back as one and all steps as one child.
- Verification and tier tests are in `test_tfactory_block.py`; `test_verification.py` and `test_tier_profile.py` are
  unchanged.

- Review r1: a nested list under a criterion now keeps its lines (`test_ingest_artifacts.py` expectation changed), and a
  Java plan with Jest also gets `jdk21` with `maven` or `gradle` in its environment.

- Review r2: files PFactory writes carry `criteria_format: indented` in their frontmatter (staged spec and plan, SpecKit
  `spec.md`). One rule in `spec_sources.py` writes and reads their lists. Only unmarked files are read as hand-written or
  as the released layout. The staged folder holds no criteria as data, so Markdown is what is read.

## Evidence

- Before the change: `import server.routes.auto_fix` without `PYTHONPATH` → `ModuleNotFoundError: client_errors`;
  with `apps/backend` on the path `server.main` imports.
- 1-4 red: `test_tfactory_block.py`, `test_criterion_blocks.py`, `test_server_start.py` → 33 failed, 63 passed
- 1-4 green: these with the verification, tier, descriptor, speckit, synthesize, stage, contract and `tests/rmux/`
  files, 8 workers → 607 passed
- 3 panel: `src/components/planning/` red 1 failed, 155 passed; green 156 passed; `tsc --noEmit` clean
- 5 red: race test with `sys.setswitchinterval(1e-6)` → stopped by the 40 s limit, a loop sits in `select`
- 5 green: the same forced run 10 times → 10 passed; `CI=true pytest tests/rmux/` with the CI limit → 63 passed
- Lint: `ruff check` adds nothing on changed files; `test_tfactory_block.py` has older format and line-length findings.
  `ratchet_lint.py` sees no files until the change is committed.

- Review r1 red: `test_criterion_blocks.py`, `test_tfactory_block.py` → 10 failed, 96 passed; start test without the path
  insert → `ModuleNotFoundError`
- Review r1 green: the affected files, 8 workers → 618 passed

- Review r2 green: 300 generated criterion sets read back equal, twice, from staged and SpecKit files; affected files,
  8 workers → 848 passed

## Review triage
- codex-diff r1: 6 findings
- codex-diff r1 F1 [blocker] criteria staged by the released version lose their flush continuation lines => fixed (apps/backend/plan/ingest/artifacts.py)
- codex-diff r1 F2 [blocker] a fence or nested list under the first line is joined into prose => fixed (apps/backend/plan/ingest/artifacts.py)
- codex-diff r1 F3 [blocker] each render and parse round trip adds two spaces to a block => fixed (apps/backend/plan/ingest/artifacts.py)
- codex-diff r1 F4 [blocker] Java with Gradle and Jest gets Node and no Gradle => fixed (apps/backend/plan/emit/environment_block.py)
- codex-diff r1 F5 [blocker] the word Python turns a Java plan with Jest to pytest => fixed (apps/backend/plan/emit/tfactory_block.py)
- codex-diff r1 F6 [blocker] the start test only imports server.main => fixed (tests/test_server_start.py)
- codex-diff r2: 6 findings
- codex-diff r2 F1 [blocker] a released flush bullet inside an open fence becomes a criterion => fixed (apps/backend/plan/ingest/artifacts.py)
- codex-diff r2 F2 [blocker] block lines gain indent or are joined on read back => fixed (apps/backend/spec_sources.py)
- codex-diff r2 F3 [blocker] parse_markdown splits a fenced or nested list of a SpecKit spec => fixed (apps/backend/spec_sources.py)
- codex-diff r2 F4 [blocker] a Java repository with a Jest plan runs npm test without Node => fixed (apps/backend/plan/emit/environment_block.py)
- codex-diff r2 F5 [blocker] a second write doubles the criterion id => fixed (apps/backend/plan/ingest/artifacts.py)
- codex-diff r2 F6 [blocker] the start test fails without the web-server packages => fixed (tests/test_server_start.py)

