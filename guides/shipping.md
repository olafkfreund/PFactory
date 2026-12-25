# Shipping PFactory

Operator runbook for building, packaging, and deploying PFactory. Covers
the three deliverables that ship together:

1. The **application image** (`Dockerfile` → `ghcr.io/dataseeek/pfactory`).
2. The **runner images** (TFactory's `docker/tfactory-runner-*`, Factory#1003 — per-framework test
   sandboxes referenced by `frameworks/*/descriptor.yaml`).
3. The **Helm chart** (`charts/pfactory/`) for Kubernetes installs, plus
   the `docker-compose.yml` path for single-host installs.

For version bumping, changelog, git tags, and GitHub releases see
[RELEASE.md](../RELEASE.md). This guide picks up from a tagged source tree
and turns it into running infrastructure.

---

## 1. Build images

### Application image

The root `Dockerfile` is a two-stage Chainguard build: stage 1 builds the
React frontend into `apps/web-server/static/`, stage 2 is the distroless
Python runtime. It runs as the `nonroot` user (uid 65532), exposes port
**3114**, and serves the FastAPI web-server (`server.main`) — including the
planning routes (`/api/plan/*`) added in `server/routes/plan_*.py`, which
need no extra build args (in-memory, `fastapi` + `python-multipart` are
already in `apps/web-server/requirements.txt`).

```bash
# Default (bank-pilot) image — no rmux binary bundled
docker build -t ghcr.io/dataseeek/pfactory:1.0.0 .

# Optional dev/demo image with the rmux Live Agent Console (Epic #44 R3)
docker build --build-arg WITH_RMUX=true \
  -t ghcr.io/dataseeek/pfactory:1.0.0-rmux .

docker push ghcr.io/dataseeek/pfactory:1.0.0
```

Validate the Dockerfile without a full build:

```bash
docker build --check .
```

### Runner images

Each test framework runs in its own sandbox image. **You normally do not build
these.** TFactory's `.github/workflows/runner-images.yml` builds, smoke-tests, publishes and
signs all six on every push to `main`, and the runner resolves bare
`tfactory-runner-*` tags to that published copy:

```
ghcr.io/olafkfreund/tfactory-runner-{pytest,jest,vitest,playwright,cypress,cloud}:latest
ghcr.io/olafkfreund/tfactory-runner-...:<commit-sha>     # what :latest points at
```

Building them by hand used to be the only way to get them, and it is what made
the lanes untraceable: nothing tied the tag a lane executed to a commit (#449).

Verify what you are about to run:

```bash
cosign verify \
  --certificate-identity-regexp \
  '^https://github\.com/olafkfreund/PFactory/\.github/workflows/runner-images\.yml@refs/heads/main$' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/olafkfreund/tfactory-runner-pytest:latest
```

Build locally only when you are **changing** a runner image. Set
`PFACTORY_RUNNER_REGISTRY=` (empty) so bare tags resolve to your build instead of
the published one, then (image names must match `runtime.image` in the matching
descriptor):

```bash
docker build -f docker/tfactory-runner-pytest/Dockerfile \
  -t tfactory-runner-pytest:latest      docker/tfactory-runner-pytest
docker build -f docker/tfactory-runner-jest/Dockerfile \
  -t tfactory-runner-jest:latest        docker/tfactory-runner-jest
docker build -f docker/tfactory-runner-vitest/Dockerfile \
  -t tfactory-runner-vitest:latest      docker/tfactory-runner-vitest
docker build -f docker/tfactory-runner-playwright/Dockerfile \
  -t tfactory-runner-playwright:latest  docker/tfactory-runner-playwright
docker build -f docker/tfactory-runner-cypress/Dockerfile \
  -t tfactory-runner-cypress:latest     docker/tfactory-runner-cypress
docker build -f docker/tfactory-runner-cloud/Dockerfile \
  -t tfactory-runner-cloud:latest       docker/tfactory-runner-cloud
```

Mirror runner images into your private registry the same way as the app
image if your cluster has no egress to public registries.

---

## 2. Single-host install (docker-compose)

For a developer laptop or a single VM. Not the production surface — use the
Helm chart for clusters. See [ContainerAPP.md](../ContainerAPP.md) for the
full quick-reference.

```bash
docker compose build
docker compose up -d

# Retrieve the auto-generated API token (first run writes it here):
docker exec pfactory cat /home/nonroot/.pfactory/.token
```

- URL: `http://localhost:${HOST_PORT:-3114}`
- Data (token, projects DB) persists in `${PFACTORY_DATA_DIR:-./data}`,
  mounted at `/home/nonroot/.pfactory`.
- Settings in `.env` next to `docker-compose.yml` reach the app (Docker Compose
  2.24.0+ or `podman-compose` 1.2.0+).
- Upgrading an existing install: check `.env` first
  ([what now applies](../ContainerAPP.md#environment-variables)), then run
  `docker compose up -d --build`.
- On Linux a new data folder needs one `chown`; the app log prints the command.
  See [ContainerAPP.md](../ContainerAPP.md#data-folder).

---

## 3. Kubernetes install (Helm)

The chart is `charts/pfactory/`. Defaults are PSS-restricted (non-root,
read-only root fs, dropped capabilities), NetworkPolicy is on (default-deny
+ 443 egress allowlist), and `replicaCount` is pinned to 1 for v1.0.

### POC mode (bundled Postgres)

```bash
helm dep update charts/pfactory
helm install pfactory ./charts/pfactory \
  --namespace pfactory --create-namespace \
  --set postgres.bundled=true \
  --set image.repository=ghcr.io/dataseeek/pfactory \
  --set image.tag=1.0.0
```

### Production mode (external Postgres + ExternalSecrets + OIDC + Ingress)

```bash
helm install pfactory ./charts/pfactory \
  --namespace pfactory --create-namespace \
  --set image.repository=ghcr.io/dataseeek/pfactory \
  --set image.tag=1.0.0 \
  --set postgres.bundled=false \
  --set externalSecrets.enabled=true \
  --set externalSecrets.backend=vault \
  --set oidc.enabled=true \
  --set ingress.enabled=true \
  --set ingress.className=nginx \
  --set ingress.hosts[0].host=pfactory.example.com
```

### Required / important values

| Value | Required? | Notes |
| --- | --- | --- |
| `image.repository` / `image.tag` | yes | `tag` defaults to chart `appVersion` (1.0.0) if unset. Point `repository` at your mirror registry if no public egress. |
| `ingress.enabled` + `ingress.hosts[0].host` | for public access | Set the host to `pfactory.<your-domain>` and wire `ingress.className` to your controller (`nginx`, `alb`, …). TLS via `ingress.tls`. |
| `postgres.bundled` | yes (pick one) | `true` installs the CNPG sub-chart (POC). `false` expects an external Postgres `Secret` named `postgres.externalSecretName` (default `pfactory-db`, key `database-url`). |
| `externalSecrets.enabled` / `.backend` | recommended for prod | One of `vault`, `aws-sm`, `azure-kv`, `gcp-sm`. Renders the matching ExternalSecret; creates the DB / JWT / OIDC / KMS / Anthropic secrets from your store. Requires External Secrets Operator installed cluster-wide. |
| `kms.backend` | yes | `fernet` (POC, local key) or `aws_kms` / `vault_transit` / `azure_kv` / `gcp_kms` for envelope encryption at rest. |
| `oidc.enabled` + `oidc.issuerUrl` / `oidc.clientId` | for SSO | Client secret comes from `oidc.clientSecretRef` (Secret `pfactory-oidc`, key `client-secret`) or via ExternalSecrets. |
| `migrations.autoApply` | prod = `false` | When `false`, an Alembic upgrade Job runs out-of-band before rollout. Set `true` only for POC/dev. |
| `workspaces.enabled` | optional | Creates a PVC at `workspaces.mountPath` and sets `PROJECT_WORKSPACE_ROOT` so portal git-clone workspaces survive pod restarts (#82). |
| `global.customCABundle.secretName` | if behind TLS proxy | Mounts a corporate root CA and points `SSL_CERT_FILE` at it. |

### Secrets to seed (external-Postgres / non-ExternalSecrets mode)

If you are NOT using ExternalSecrets, create the plain Kubernetes Secrets
the chart references:

```bash
# Database URL (key MUST be "database-url")
kubectl -n pfactory create secret generic pfactory-db \
  --from-literal=database-url='postgresql+asyncpg://user:pass@host:5432/pfactory'

# Fernet key for at-rest KMS (kms.backend=fernet)
kubectl -n pfactory create secret generic pfactory-kms \
  --from-literal=fernet-key="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"

# OIDC client secret (only if oidc.enabled=true)
kubectl -n pfactory create secret generic pfactory-oidc \
  --from-literal=client-secret='<oidc-client-secret>'
```

Optional operator secrets (see comments in `charts/pfactory/values.yaml`):
`claude-remote-credentials` (Remote Control), `pfactory-mcp-credentials`
(MCP cloud-provider creds), `pfactory-metrics` (scrape bearer token).

### Emitting again

A live emit reuses the epic and child issues this session already created and
creates only the missing ones. A dry run, or a live emit refused by governance,
does not change that record.

What was created is only reused for the same plan and the same repository
(#1296). A live emit is refused, and a dry run shows the same error, when:

- the session already created issues in another repository. Emit to that
  repository, or discard the session and submit the plan again. A session that
  is already `emitted` cannot be discarded: submit the plan as a new session.
- the plan was edited or processed again and now gives a different epic or child
  issues. Close the issues the earlier version created, discard the session,
  then submit the plan again.

A hosted session already `emitted` still just returns its stored record, for the
same repository. An older spelling of it (a URL, `.git`) counts as the same. A
session stored before #1296 has no note of the plan version: the repository is
checked, and the issues are taken to belong to the current plan.

A session that lost its child numbers to a dry run or a refused emit before #1273
cannot emit its issues again: a dry run shows an error that names the epic, and a
live emit is refused with it (a hosted session already `emitted` just returns its
stored record). Search the repository for `Part of #<epic>` and create by hand
only a child issue that is missing.

GitHub can hold an issue whose number PFactory never saved: the emit was
interrupted, a create call failed or timed out after GitHub accepted it, or the
plan could not be saved. The next emit creates it again, so check the repository
before emitting after any of these.

### Running more than one replica

Plan sessions live in the shared Postgres store (`DATABASE_URL`), so every
replica sees the same sessions. Two guards make writes from several replicas
safe (#758):

- **One emit per session.** A live emit takes a lease on the session row in
  the store. A second live emit of the same session, from any replica, is
  refused while the lease is held. Dry runs take no lease and are never
  refused. Once the lease is held the session is re-read, so a session another
  replica already emitted is not emitted twice.
- **No lost updates.** Every session save is a compare-and-set on a version
  number. A save based on an out-of-date copy is refused instead of
  overwriting the newer one.

Both refusals answer **409 Conflict**, and both are safe to retry:

| Error | Meaning | What to do |
| --- | --- | --- |
| `EmitInProgressError` | Another replica holds the emit lease, or the store could not be reached (or the migration has not run) to take it. The emit fails closed: it never runs unguarded. | Wait for the other emit to finish, then reload the session. If the store is down, fix it first. |
| `StaleSessionError` | Another replica changed the session after this one read it. Returned by emit, approve, reject, discard, waive, process and the other session writes. | Reload the session and repeat the action. |

`PFACTORY_EMIT_LEASE_TTL_SECONDS` sets how long a lease lasts before another
replica may take it, so a pod that dies mid-emit does not block the session
forever.

- Default, and what you get when it is unset: `1800` (30 minutes), well above
  any observed live emit.
- An invalid or non-positive value falls back to the default.
- A higher value suits very slow emits; a lower one frees a crashed pod's
  session sooner.

Without `DATABASE_URL` there is no shared store: each process keeps its own
sessions and only an in-process lock guards emits, so run exactly one replica.

A pod that applies migrations on boot (#774):

- **Attaches to the shared store in the same boot**, with no restart. The
  store is checked again right after the boot migrations, whether
  `MIGRATIONS_AUTO_APPLY` is `true` (the pod migrates) or `false` (the pod
  only verifies the schema is at head).
- **Logs it.** When the table only appeared with this boot's migrations, the
  log has `plan sessions attached to the shared store after boot migrations
  (#774)`. When it already existed, the usual `PFactory plan sessions are
  SHARED` line appears instead. If the log shows `plan_sessions table is not
  ready` and neither of those lines follows it, the pod is running
  per-process.
- **Attaches the durable job-state store the same way (#777).** Admission and
  the KEDA queue signal (`job_states`) need it. When that table only appeared
  with this boot's migrations, the log has `plan state attached to the durable
  job-state store after boot migrations (#777)`; otherwise the usual
  `PFactory plan state is DURABLE` line appears at startup.
- **Refuses after migrations, not before.** With
  `PFACTORY_REQUIRE_SHARED_STORE=1` and more than one replica, a pod with no
  store fails in the startup hook, after the migrations have run, instead of
  crashing while the routes load.

The audit log hash chain (#806):

- **Writes are serialized.** On Postgres, every audit write, and the GDPR
  erasure's re-chain, takes one transaction-scoped advisory lock before
  reading the chain head. It is held until that transaction commits. So
  concurrent requests and replicas extend one linear chain instead of forking
  it. On SQLite, the database's single writer does the same job.
- **The chain order is `chain_seq`,** not `created_at`. `created_at` is the
  transaction's start time, so concurrent writers can sort out of link order.
  `chain_seq` is gapless, set to head + 1 under the lock, and not part of the
  hash, so every existing `prev_hash` stays valid. The migration numbers the
  existing rows in `created_at, id` order.
- **Exports carry it.** `/api/audit/export` streams rows in `chain_seq`
  order. JSON rows have a `chain_seq` key, and CSV has `chain_seq` as its
  last column. Verify an export in that order:
  `python -m server.audit verify-chain <export.ndjson>`.

**Do not raise the replica count yet.** The KEDA scaler pins PFactory to one
replica (factory-gitops#268). The shared session store covers plan sessions,
but other state is still held per pod: WebSocket fan-out (#804) and phantom
`queued` rows in the KEDA metric (#808). Already shared: the email OAuth connect
state (#807; the portal's GitHub CLI sign-in refuses when
`PFACTORY_REPLICA_COUNT` is above 1), and running tasks, insights replies,
changelogs and PR reviews (#805: `run_leases`, so status, the duplicate-run
guard and stop work from any replica; a stop sent to another replica takes
effect within one `PFACTORY_RUN_LEASE_HEARTBEAT_SECONDS`). Lifting the pin is
factory-gitops#273, which waits on the rest.

### Validate before applying

```bash
helm lint charts/pfactory
helm template pfactory charts/pfactory \
  --set image.repository=ghcr.io/dataseeek/pfactory --set image.tag=1.0.0 \
  | kubectl apply --dry-run=client -f -
```

---

## 4. The MCP server

PFactory ships a stdio MCP server so Claude Code (or any MCP client) can
drive the platform. It is a **local subprocess**, not a network service —
nothing in the Helm chart or the app image launches it. It is wired through
the repo-root [`.mcp.json`](../.mcp.json):

- Server name: `pfactory`
- Launch script: [`scripts/start-pfactory-mcp.sh`](../scripts/start-pfactory-mcp.sh)
  (`scripts/start-pfactory-mcp.cmd` on Windows)
- The script execs `python -m mcp_server.pfactory_server` from the
  `apps/backend/.venv` created by `npm run install:backend`.

It talks to a running web-server over HTTP using these env vars (defaults
in `.mcp.json`):

| Env var | Default | Purpose |
| --- | --- | --- |
| `PFACTORY_API_URL` | `http://localhost:3114` | Web-server base URL (matches the app's `APP_PORT=3114`). |
| `PFACTORY_API_TOKEN_FILE` | `~/.pfactory/.token` | API bearer token, auto-generated on first web-server run. |
| `PFACTORY_PROJECT_DIR` | `${CLAUDE_PROJECT_DIR:-.}` | Repo root for project-scoped operations. |

To use it: start the web-server (compose, Helm, or `python -m server.main`),
then open the repo in Claude Code — the project-scoped `.mcp.json` registers
the `pfactory` server automatically. Point `PFACTORY_API_URL` at your
deployed Ingress host (e.g. `https://pfactory.example.com`) to drive a
remote install.

---

## Requirements

- Kubernetes 1.27+ and Helm 3.16+
- (POC) the `cloudnative-pg` chart repo when `postgres.bundled=true`
- (prod) External Secrets Operator when `externalSecrets.enabled=true`
- Docker / Podman to build the app and runner images
