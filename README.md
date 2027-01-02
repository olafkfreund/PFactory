<p align="center">
  <img src="docs/assets/logo/pfactory-logo.svg" alt="PFactory — Plan Factory" width="440"/>
</p>

# PFactory

**Turns a brief into a plan a person can review before coding begins.**

[Docs](https://pfactory.freundcloud.com/) · [Service page](https://factory.freundcloud.com/pfactory/) · [Get started](https://factory.freundcloud.com/run-locally/)

<img src="https://factory.freundcloud.com/assets/showcase/pfactory-plan.webp" alt="An approved plan in PFactory with its review score and seven review lenses" width="880">

<sub>From the run of 30 December 2026: the approved plan with its own review.</sub>

**In:** a card or a brief with acceptance criteria, as text, Markdown, PDF or Word, and the target repository if there is one.<br>
**Out:** a reviewed plan and, after approval, a signed task contract for AIFactory or a set of GitHub issues.<br>
**A person decides:** to approve the plan or to return it with feedback.

## Part of Factory

[Factory](https://factory.freundcloud.com/) is an open, self-hosted pipeline that takes a card on a board through a
reviewed plan, code and independently run tests, with a person approving at the gates.
[One run](https://factory.freundcloud.com/one-run/) follows a real card from start to end, with what worked and what did
not.

| Service | Its job |
|---|---|
| **PFactory** | Plans. Turns a brief into a plan with tasks, reviews it and waits for a person to approve. |
| [AIFactory](https://github.com/olafkfreund/AIFactory) | Codes. Builds the approved plan on its own branch and can open a pull request. |
| [TFactory](https://github.com/olafkfreund/TFactory) | Tests. Writes and runs its own tests against the build, apart from the coder. |
| [CFactory](https://github.com/olafkfreund/CFactory) | The cockpit. A board of cards; each card shows its plan, code and test stage. |
| [RFactory](https://github.com/olafkfreund/RFactory) | The voice way in. A bot that joins team calls and runs standups from the board. |

## What happens to a brief

Hand PFactory a request — uploaded as docx / pdf / markdown, or via the MCP
control plane, a CLI, or a GitHub issue/discussion. PFactory:

1. **Ingests** it into a normalized model (markdown / Gherkin / EARS / pdf / docx).
2. **Enriches** it with *live* organizational context — internal wikis and
   **Backstage** (catalog, TechDocs, golden-path templates), plus *read-only*
   introspection of running **Kubernetes / OpenShift / Azure / AWS / GCP**
   (load, quotas, policies, resources), **Terraform**, and cloud best-practice
   MCP servers.
3. **Decomposes** it into an epic and child issues; for software targets it adds a
   task breakdown, a testing strategy, and a generated CI/CD definition.
4. **Assesses feasibility** before any code — coarse cost, a calibrated effort
   rollup, IAM access (grant/deny per action), and a read-only local-cluster
   build/run probe.
5. **Reviews** it through architecture / security / best-practices / feasibility
   gates (hybrid deterministic policy-as-code plus LLM lenses) against pluggable
   templates that carry rules, then a **hard readiness gate** and a single
   **human approval**.
6. **Emits** a **signed Task Contract** plus governed, tagged **GitHub epics and
   child issues** — the durable source of truth that **AIFactory builds** and
   **TFactory verifies**, threaded by a shared correlation key.

Everything is pluggable: add MCP servers, skills, agents, and Backstage-compatible
templates via a declarative registry. Templates stay current — PFactory watches
the clouds and proposes updates via pull request.

More: [Planning and trust](docs/planning-and-trust.md).

## The planning pipeline

```mermaid
flowchart TD
    R["Request<br/>(docx / pdf / markdown / Gherkin / EARS,<br/>via upload, MCP, CLI, or a GitHub issue)"] --> I["Ingest<br/>(normalized plan model)"]
    I --> E["Enrich<br/>(live cloud + Terraform + Backstage / wikis, read-only)"]
    E --> D["Decompose<br/>(epic + child issues, deps, testing strategy, CI/CD)"]
    D --> F["Feasibility<br/>(cost · effort · IAM access · local-cluster probe)"]
    F --> V["Review lenses<br/>(architecture · security · best-practice · feasibility)"]
    V --> G{"Hard readiness gate"}
    G -->|"fails"| W["Blocked — fix, or a human records a<br/>hash-bound waiver"]
    G -->|"passes"| H["Human approval"]
    H --> X["Emit: signed Task Contract<br/>+ governed GitHub epics / issues"]
    X --> AI["AIFactory builds -> TFactory verifies -> CFactory watches"]
```

The plan is the reviewed artifact: every gate is named and inspectable, waivers and
the approval are bound to the plan's content hash, and the emitted contract is HMAC
signed — so the work that ships is provably the work that was approved.

## The hard readiness gate

A plan cannot be emitted until these checks pass (or a human records a waiver bound
to the plan hash):

| Check | Hard | Waivable | What it blocks |
|---|---|---|---|
| `children-present` | yes | no | The epic produced no work units. |
| `criteria-present` | yes | yes | No explicit acceptance criteria. |
| `criteria-self-consistent` | yes | yes | A worked example whose arithmetic contradicts an invariant stated in the same criteria set (`total` = `net` + `vat` alongside an example summing to a different total) — no implementation can satisfy both. |
| `ac-child-coverage` | yes | yes | A criterion maps to no child issue. |
| `deps-sound` | yes | cycles: no | Dependency cycles or dangling edges. |
| `access-granted` | yes | yes | A required IAM action is denied. |
| `env-buildable` | yes | yes | The target environment can't build/run the work (read-only local-cluster probe). |
| `enrichment-integrity` | yes | yes | A live-infra adapter failed on a cloud-relevant plan. |
| `language-reconciled` | yes | yes | A non-migration plan's spec language disagrees with the repo it was read from (closes the wrong-language trap at the source). |
| `change-footprint-surfaced` | yes | yes | A modify/migration plan whose target repo was never read (no code-aware footprint). |
| `constitution-grounded` | yes | yes | A SpecKit constitution is present but the plan does not honor its articles. |
| `deployment-pipeline-present` | yes | yes | A deployment-bearing plan carries no deployment pipeline definition. |
| `no-blocking-findings` | yes | **never** | A hardcoded secret or policy violation. |
| `decompose-trustworthy` | yes | yes | The decomposer silently fell back to a heuristic. |
| `ac-testable` / `access-verified` | no (advisory) | yes | Vague criteria; unverified access. |

## Plans grounded in your code, standards, and target

PFactory does not plan in a vacuum. Before it decomposes, it grounds the plan in
the reality of what it is changing:

- **Code-aware planning (RFC-0010).** A read-only reconnaissance stage
  (`plan/recon/`) does a static, single-branch, blobless checkout of the target
  repo — git hooks disabled, size/time capped, always torn down, and it **never
  executes repo code** — then builds a `RepoMap` and a static Terraform / Helm /
  Kubernetes inventory. Acceptance criteria and child issues are mapped to **real
  files**, so subtasks ship populated `files_to_modify` / `files_to_create`. The
  planning **language comes from the repo**, not from plan-text keywords, and a
  language/migration mismatch **halts** rather than silently emitting the repo's
  language. Language-directional rewrites ("port X from Python to Rust") extract
  the behavioral contract by AST and produce an equivalence lane for TFactory.
- **SpecKit / constitution ingest (RFC-0015).** PFactory ingests a
  [SpecKit](https://github.com/github/spec-kit) `.specify` spec and its project
  constitution; the `constitution-grounded` readiness check holds the plan to the
  constitution's articles, and an approved plan can emit a constitution + spec
  back out as governed docs.
- **Deployment-aware planning (RFC-0013).** Deployment-bearing plans are checked
  for a real deployment pipeline definition (`deployment-pipeline-present`) and
  carry a deployment feasibility assessment into the contract.

## Security posture

The planner reads untrusted input (uploaded specs, repos it clones, caller-supplied
ids) and reaches real infrastructure, so the trust boundaries are hardened:

- **Path-injection barrier (#335).** Caller-supplied spec/task ids are validated
  and barriered before they ever compose a filesystem path; file-browser and
  project endpoints are confined to the workspace root. Traversal is rejected at
  the choke points, not per-caller.
- **Shell-grammar allowlist (#129).** Agent tool commands are parsed with a real
  `bashlex` AST walker that surfaces every nested command inside `$(...)`,
  backticks, and pipes to the allowlist; `PFACTORY_STRICT_COMMAND_PARSING=1` fails
  closed on unparseable input.
- **Fail-closed exposure surface.** `/mcp` returns 401 when
  `PFACTORY_MCP_SECRET` is unset outside dev, credentialed CORS rejects wildcard
  origins, and the server refuses to boot with `DISABLE_AUTH` on a non-loopback
  host. CodeQL code scanning runs in CI.

## Quickstart (NixOS / flake-based)

```bash
nix develop                 # one-command dev environment
pfactory-minimal-venv       # apps/backend/.venv with pytest+pytest-asyncio
pfactory-test               # the non-SDK backend suite
bootstrap-venv              # full backend SDK install (graphiti, claude-agent-sdk, …)
```

The dev shell brings in Python 3.15, Node 26 (the versions of the image), uv, git, gh, just, ripgrep, jq and
docker-client, plus `bootstrap-venv`, `ladybug-install` (the graph memory's database), `pfactory-minimal-venv`, `pfactory-test`,
`verify-fork`. For `direnv`: `nix profile install nixpkgs#nix-direnv && direnv allow`.

> **Non-Nix npm users:** the nix devShell sets `NODE_ENV=production`, so
> `npm install` skips devDependencies (incl. vitest). Inside `nix develop`,
> `unset NODE_ENV` first.

## Running the portal

```bash
# Backend (FastAPI on :3114)
cd apps/web-server && python -m server.main

# Frontend (Vite dev server on :3115)
cd apps/frontend-web && npm install && npm run dev
```

Then visit **http://localhost:3115** for the PFactory Planning Portal. The board
moves a plan through **Plans ready → Human Review → Done**: ingest a plan, watch it
process, review the cited gate scores and the readiness report, approve, and emit.

## Run on any LLM

PFactory routes each phase to a provider purely from the model string — no separate
provider switch. Supported: the Claude Agent SDK (primary), OpenAI Codex, Gemini
CLI (Antigravity), GitHub Copilot CLI, Ollama (local), and any OpenAI-compatible
endpoint (vLLM / LM Studio / OpenRouter / Together / Groq / LocalAI). The PARR line
has run end-to-end on Gemini. An honest data-egress badge
(`python apps/backend/byo_llm.py <model>`) tells you whether a run keeps data on
your network. See [`guides/byo-llm.md`](guides/byo-llm.md).

## Connect to your environment — Credential Broker

Planning and feasibility need to reach real services (a staging API, a Kubernetes
cluster, a cloud project) read-only — but secrets must never land in the repo. The
Credential Broker resolves credentials from a pluggable backend and exposes them
ephemerally:

- **Backends:** Azure Key Vault, AWS Secrets Manager, GCP Secret Manager,
  HashiCorp Vault, local sops / age / agenix, or plain env. One ref syntax
  (`vault:path#field`, `gcp-sm://proj/secret`, `sops:file#key`, …); cloud SDKs load
  lazily so an absent package never breaks startup.
- **Ephemeral and redacted:** file credentials (kubeconfig, GCP ADC) are written
  `0600` to a per-task scratch dir and wiped when the task ends; resolved values
  are redacted from logs.
- **Honest egress:** off by default — no cloud credential is resolved unless the
  project opts in. `python -m pfactory_secrets.cli audit` prints a secret-free
  manifest of exactly what would leave your network.

## Tests

```bash
# Backend
PYTHONPATH=apps/backend apps/backend/.venv/bin/pytest -q tests/

# Frontend (under nix devShell, unset NODE_ENV first)
cd apps/frontend-web && ../../node_modules/.bin/vitest run

# Fork-hygiene check (every stray AIFactory reference is allowlisted explicitly)
scripts/verify-fork.sh --no-import
```

## Docs

Full documentation: **https://pfactory.freundcloud.com/**

- [Architecture](https://pfactory.freundcloud.com/architecture/) — the planning pipeline, modules, dataflow
- [Planning and trust](https://pfactory.freundcloud.com/planning-and-trust/) — how PFactory plans and why you can trust it
- [Market positioning](https://pfactory.freundcloud.com/market-positioning/) — how we differ, the PARR-line value, why it's better
- [Roadmap](https://pfactory.freundcloud.com/roadmap/) — what's shipped and what's next

In-repo guides (`guides/`): `byo-llm.md` (run on your own infrastructure),
`spec-sources.md` (ingest markdown / Gherkin / EARS), `credentials.md` (the
Credential Broker), and the handover/MCP guides.

## Project tracking

- **Epic and sub-issues:** https://github.com/olafkfreund/PFactory/issues
- **Discussions / questions:** open an issue with the `question` label

## License

[MIT OR GPL-3.0](LICENSE).
