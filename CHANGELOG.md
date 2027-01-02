# Changelog

## Unreleased

### Bug Fixes

- An agent no longer loses the result of a command it started in the background. PFactory closes a session when its turn ends,
  so sessions now run their commands in the foreground. (#1386)

## 0.12.1 - 2027-01-02

### Bug Fixes

- A new app is built, tested and delivered with the Python, Node or Go version that its brief names; "Python 3.12" used
  to give 3.13. A version that cannot be provided is shown in the plan review. (#1382)

## 0.12.0 - 2027-01-02

### Features

- One package list for image, CI and developer shell: `requirements.lock` names every Python package with its hash, so a
  commit always gives the same packages. `nix develop` has Python 3.15 and Node 26 like the image; the second, outdated
  `shell.nix` is gone. `scripts/lock-python.sh` renews the list (Factory#4091).
- A plan for a new app in Python, JavaScript, TypeScript, Go or Rust asks for a committed environment: `flake.nix`,
  `flake.lock` and the language's lock file become part of the app's repository (olafkfreund/Factory#4091).

## 0.11.6 - 2027-01-02

### Features

- `POST /api/plan/sessions/{id}/discard` takes `stop_run` to stop a plan while it is being planned; nothing the stopped
  run writes afterwards is kept (CFactory #584).

### Bug Fixes

- UI: the Settings header shows the project name, not the pod path; small badges use the caption size; toggles have names. (olafkfreund/Factory#3873)
- CI tests the service on Python 3.15, the version the image ships; one job stays on 3.12 (Factory#4000).

## 0.11.5 - 2027-01-02

### Bug Fixes

- A release moves `latest` and `latest-rmux` only after its GitHub release exists, and a version older than a tagged one
  is refused before any image is pushed (#1368).
- The signature checks after signing wait up to a minute for the registry, and the Release workflow can be
  rerun when the tag is on the same commit and has no release yet.
- The words "next" and "rest" in a plan no longer add the browser or API test lane; framework names count as whole words (#1346).
- Swift, Kotlin and Java plans no longer ask for pytest. Java plans run `mvn test`, or `gradle test` when they name Gradle,
  and get TFactory's unit lane only: a Java app's web page gets no browser test, unless the plan names Jest or vitest (#1354).
- A criterion with an example block keeps its line breaks in the testing strategy, the Spec Kit documents, staged
  artifacts and the previews (#1359).
- The web server starts on a clean copy without `PYTHONPATH` (#1350).
- The rmux attach race test can no longer hang, and a hang in that CI job ends after a minute with stacks (#1342).
- A terminal session that nobody watched no longer leaves a process behind when it ends. (#1366)

## 0.11.4 - 2026-12-31

### Bug Fixes

- A criterion keeps the indented block after a blank line, for example an exact output. The import dropped it without
  a word (#1357).
- A plan that names its access scope in the plural ("no permissions beyond ...") is no longer stopped for lacking one
  (#1357).

## 0.11.3 - 2026-12-31

### Bug Fixes

- A plan for a new Go, Rust or TypeScript app names that language, its test tool and its toolchain. Every plan for
  an empty repository said Python (#1352).

## 0.11.2 - 2026-12-30

### Bug Fixes

- A Python service with a page in plain HTML, CSS and JavaScript is planned as a Python project. Its test task
  asked for JavaScript files (#1345).

## 0.11.1 - 2026-12-30

### Bug Fixes

- The route authorization test reads a guard registry and fails a new route that has no guard and no stated
  reason. Who may do what does not change (#1251).
- A project link such as `/p/demo` opens the same project in every browser, also after a project with the same name was removed (Factory#3869).
- The plan review reads "it stores no personal data" and "no personal data is stored" as what they say.
  They raised a privacy alarm that blocked the plan (#1337).

### Security

- The image carries `tar` 8.1.5 inside npm instead of 8.0.2 (CVE-2026-162048, CVE-2026-162092).

## 0.11.0 - 2026-12-29

### Features

- `POST /api/plan/sessions/ingest-text` takes `process`: planning starts by itself after the import (#1332).

### Bug Fixes

- The plan review no longer asks for privacy facts because of words the plan rules out, such as "no login"
  or a list under "Out of scope" (#1331).

## 0.10.2 - 2026-12-28

### Bug Fixes

- `docker compose up -d --build` over an existing installation no longer stops with `permission denied`
  on a private folder in `data/`, such as `data/gh` (#1327).
- Two servers that start on an empty database at the same time both come up. With login switched off, the
  second one could fail on the default user the first had just created (#1325).

## 0.10.1 - 2026-12-28

### Features

- `POST /api/plan/sessions/{id}/process` takes `text` with `expected_version`: the whole plan text
  is replaced, only over the version the caller read, and planned again. A plan that was approved,
  emitted or changed meanwhile is left as it is and answers 409. Session answers have a
  `plan_version` (#1316).

## 0.10.0 - 2026-12-28

### Security

- Reading stored secrets, changing deployment settings or credentials, running installs, logins, pulls and updates on the host, opening or driving a terminal, `/api/contract-events`, writing the host GitHub token into a project, detecting tools and accounts on the host, listing the host GitHub account, registering a project from a local path, scanning host folders outside a project, typing in the live agent console, and reading server logs or cross-project search now need a deployment administrator: the shared API token, a local user with role `admin`, or an OIDC user who is admin or owner of the OIDC default organization. Other signed-in users get 403, including project admins who used terminals before. An administrator's API key needs the `admin` scope; `task:merge` keys no longer pass, so automation on these routes needs a new key. See `guides/api-tokens.md`.
- Repositories are cloned with `core.symlinks=false`, so a link in a repository cannot point at a host file.
- No request follows a link that is already on disk out of a project, its task folder or its clone, for reading, writing or deleting. A project that relies on such a link (for example a `.venv` pointing into the system) shows an error on that file.
- A personal `acw_` key works only in its own organization; changing members, roles or organizations, revoking keys, erasing a user and reading the audit log need the `admin` scope. Automation with narrower keys on these routes needs a new key.
- Let only people you trust start agent runs, clone projects or set a project's MCP commands: agents run commands as the server user.
- `POST /api/auth/register` is closed: it needs the shared API token (or auth switched off).
- `POST /api/users/{user_id}/gdpr-erasure` needs that user or a deployment administrator.
- `GET /api/settings/token` returns only the last 4 characters; `GET /api/settings` masks stored keys and drops undeclared ones for non-administrators, and masks undeclared key, token, secret and password entries for administrators.
- OIDC installs: map an identity-provider group to `admin` (`oidc.groupToRole` / `APP_OIDC_GROUP_TO_ROLE`), or no SSO user is an administrator.
- Before and after upgrading, follow the steps in `guides/api-tokens.md` (check automation keys; shared token, JWT secret and `acw_` keys first; then accounts, audit, KMS key, other secrets).

### Bug Fixes

- One issue is now handed to Copilot or GitLab Duo only once per project. Before, two tasks
  linked to the same issue could both be handed over, so the work could be paid for twice. Start
  and Auto-Fix now refuse the second one and change nothing, also when both run at the same
  moment, and also when the first hand-over was never confirmed. Auto-Fix does not build such an
  issue here either (#1318).
- Ticking "Delegate coding to the project's autonomous agent" no longer ends in a paid build here.
  When such a task cannot be handed over (it has no linked issue, which is so for every task made
  in the wizard today, or the project's git provider has no agent), Start now says so and starts
  nothing. Recover, plan approval, a finished spec creation, automatic continuation and retries no
  longer start a build of a ticked task here; what a run already going has built keeps its state,
  and otherwise press Start to hand it over. When a start is refused, the card shows where the server has it.
  `POST /api/tasks` and task updates now keep the choice, and the task page shows it (#1312).
- A task handed to Copilot or GitLab Duo is now followed by the server itself, also with no page
  open and with Auto-Fix off. Every 5 minutes (`APP_DELEGATION_FOLLOW_INTERVAL_MINUTES`, `0` turns
  it off) the agent's pull request is noticed, open, merged or closed without merging, and a
  hand-over with none after 24 hours is marked declined. Nothing is started. After the upgrade, old
  hand-overs with no pull request are marked declined on the first check. A Copilot pull request is
  now also recognised with the `gh` provider, and `#12` no longer matches `#123` (#1310).
- Start on a task that is already handed to Copilot or GitLab Duo is now refused and runs
  nothing, so the plan is not paid for twice and no second agent is assigned. A hand-over the
  provider refused, or that the agent declined, can be started again; after an unanswered one,
  check the issue and use Recover. Two clicks on one Auto-Fix issue make one spec. A planning
  run for a hand-over no longer marks the task as completed (#1308).
- An issue is no longer shown as delegated to Copilot or GitLab Duo when nobody was assigned,
  or when the planner failed, ran out of time or made no plan. The task and the Auto-Fix item
  say why, and you can start it again (#1305).
- A delegated issue's planning run is no longer continued as a full paid build on this server
  (#1305).
- A `gh` call that may write (a comment, a new issue, a merge) is no longer repeated after a
  time-out; it may have reached GitHub the first time (Factory#4072).
- A `gh` call that runs out of time now ends in time, also when something it started
  still holds its output (Factory#4068).
- Auto-Fix no longer starts a run for every new issue at once (#1299). One poll of a project
  starts at most 3, oldest first; the rest wait for a later poll, and the log and the `check-new`
  answer (`waiting`) say how many. Change the limit with `APP_AUTO_FIX_MAX_STARTS_PER_ROUND`
  (0 starts none). Overlapping polls of one project no longer start an issue twice, and the page
  no longer sends a second start for each issue the server had just started. Waiting issues start
  only on a later poll: every 5 minutes while the project's GitHub Issues page is open, on Refresh,
  or on a direct `check-new` call. On GitHub a poll now reads the newest 1000 open issues (was 100).
  **This can mean more paid runs than before:** open issues older than the newest 100 are now
  started too, oldest first, a few per poll, until none are left. If that backlog should not start,
  turn Auto-Fix off or set `APP_AUTO_FIX_MAX_STARTS_PER_ROUND=0` before upgrading.
  A poll of a project with Auto-Fix off now starts nothing, also from a tab that was left open or a
  direct `check-new` call. Switching it off during a round stops the starts still to come; a run
  already starting is not stopped. GitLab and Azure DevOps still read 100. A poll also skips an issue a task
  was already made from, and is refused when the project's local folder is missing. Reload open
  portal tabs after upgrading: an old tab still sends the second start, and on delegated projects
  that repeats the paid planner run.
- A repeated emit no longer reuses issues made for another version of the plan or in another
  repository (#1296). Before, child issues were matched by key alone, so a new plan's child could be
  skipped and linked to an old issue. Such an emit is now refused and a dry run says why; an
  interrupted emit of the same plan still resumes without duplicates. A session stored before this
  change has only its repository checked.
- **docker compose (#1284):** settings in `.env` now reach the app. A data folder that uid
  65532 cannot write now stops the app with the one `chown` command to run, instead of a
  traceback. No file is re-owned for you. Values in an existing `.env` that were ignored now
  apply, so check it before upgrading (triager write flags, API keys and paths included), then
  run `docker compose up -d --build`. Images built earlier may contain `./data`: do not share
  them. Needs Docker Compose 2.24.0+ or `podman-compose` 1.2.0+.
  A comma-separated `APP_CORS_ORIGINS` no longer stops the server at startup.
- GitLab lists apply the label and branch filter on the server and read every page up to the limit, so labelled issues behind the first page are found. Azure DevOps work items count as closed in every process, custom states included (the hub's fix, Factory#4062).
- Approve, Reject, Apply suggestions and Send stay busy when you leave a plan and come back while the request still runs. A second approve of an approved, unchanged plan is refused with 409 and the first approver and time are kept; a signed-in user can still approve after a token approval. A second reject of a rejected plan is refused with 409 too. If a request never answers, reload the page (#1286).
- The Helm chart now has the `extraEnv` value its values file mentions (#1291). Entries are added to
  the app container as written, so secrets can come from `valueFrom`. Before, the value was ignored.
  If your values already hold `extraEnv`, it takes effect now: it must be a list and must not repeat
  a variable the chart sets. Agent sessions see such a variable only if it is allowlisted or named
  in `PFACTORY_AGENT_ENV_EXTRA`. The values file no longer says Azure managed identity works through
  `AZURE_USE_MSI`: it is not supported for the sandboxed agent yet.
- A refused or failed Send (emit) or Re-process keeps the server's reason on the page, and the typed
  edit stays marked unsaved unless the server saved it first. Before, the reason vanished at once and
  the edit looked saved. After any refused action on a plan, waivers included, the page reads the plan
  and the board again. A refused action or a refused new plan no longer replaces the planning page
  with the error and a Retry button (#1295).
- An emitted or discarded plan is final (#1274). Approve, reject and process are refused like an
  edit is, over REST and MCP, so a published plan is no longer marked rejected or planned again.
  An emitted plan cannot be discarded. A discarded plan also refuses waive, re-gate, access
  approval, emit and stage polling. The portal hides or disables these actions and says why. A
  rejected plan can still be processed again. Sessions already moved off emitted or discarded are
  not repaired.
- A Markdown plan with a `gherkin` code block (or a code block full of "shall" lines) is read as
  Markdown when it has bullets or table rows under an **Acceptance Criteria** heading, or a line
  starting `AC#N:`, outside the block. The scenarios in the block are then not criteria.
  Otherwise it imports as before, also with bullets or tables under other headings. So does a
  plan whose Acceptance Criteria section itself holds the `Scenario:` or "shall" block.
- Rows of a Markdown table under an acceptance or requirements heading are now criteria when the
  document has no bullets there and no `AC#N:` lines, one per row with the cells joined by `|`. A
  document that has either is read as before and its tables add nothing. A spec-kit `spec.md`
  reads only tables with a Criterion or Criteria column (#1292).
- Plan import keeps every acceptance criterion: a `#` line inside a code fence is no longer a heading, DOCX tables stay where they stand (rows under an acceptance or requirements heading are criteria), and a UTF-8 byte-order mark no longer hides the first line (#1279).
- Ordinary wording such as "Password: at least 12 characters" or "{token: <jwt>}" is no longer reported as a hardcoded secret, so such a plan can be approved. A value that looks like a secret, or a doubtful one, is still reported, also when such a value follows later in the same paragraph or list item. A plan that was already blocked keeps its stored review until you re-process it (#1278).
- A dry run, or a live emit refused by governance, keeps the epic and child issue numbers an earlier live emit recorded, so the next live emit reuses them. Before, it dropped the child numbers and the next live emit created those issues again. A session that already lost them cannot emit its issues again: a dry run shows an error naming the epic and a live emit is refused with it; create only a missing child by hand (a hosted session already `emitted` returns its record) (#1273).
- The plan pane no longer goes blank, or shows another plan's error, when an action or a load for a plan you have left finishes. Re-process is off while another plan action runs (#1275).

## 0.9.13 — a plan is discarded only in the state you saw (2026-12-25)

- Discard takes an optional `expected_status`. A session in another status is kept and the answer is 409 with `code: status_mismatch`, so an approval made after the caller read the session is not undone. Without the field nothing changes. The stale-ingest sweep now sends it, so a session approved during a sweep is kept (#1271).
- GitLab: an `/approve` comment counts only from a current member. Before, a blocked, unconfirmed or expired member whom GitLab still lists could approve a stage (#1265).
- GitLab: a person's access is read from the exact user name and that user's own membership. Before, it came from the first hit of a search, which could be somebody else. Inactive, expired and unclear memberships count as no access (#1264).
- The image build stops when the rmux download, its checksum or its unpacking fails, and it tries the download again after a temporary refusal. Before, a wrong checksum printed an error and the archive was installed anyway (#1260).
- **plan API (#1258):** a slow plan store no longer stops the whole replica. Approve, reject, discard, re-gate, edit, delete, ingest and the plan reads now run the store call in a worker thread. Within a replica, actions on one plan still run one at a time.
- A repository clone, fetch or pull no longer opens the desktop's password window: the askpass program from the environment or from git's `core.askPass` is not started. SSH key passphrases are no longer asked in a window either; load the key into `ssh-agent`. A configured git credential helper still runs (#1259).
- An action that holds a plan (waive, approve, emit and the like) no longer takes one of the `PFACTORY_MAX_CONCURRENT_PLANS` slots; a waive, re-gate or access approval refused before the first stage setup names that setup and says to retry only when the stage poller will run it; the waive and access approval routes run off the event loop (#1237).
- A plan change the shared session store did not take now answers 503 instead of success. An emit or handoff still finishes, and the error names the issues, PR or task it created (#1246).
- Issue staging reads the base-branch policy and its own intent branch without checking out the whole repository, so a large repository no longer blocks setup; a setup that still cannot go on logs why (#1250).
- Plan session rows and completion events now carry `repo`, the target repository, when it matches a configured project, and null otherwise (#1224).
- An edited plan whose old intent branch was already pushed is published on a new branch; the old branch is left in place (#1245).
- Removed the unused `plan.agent_api.plan_process`, which ran a plan without holding its row (#1244).

## 0.9.12 — a replaced run writes nothing (2026-12-23)

- **A run that another run replaced no longer writes the plan (#1238).** Its save is refused, and its setup opens no pull request.
- **A rejected plan gets no draft pull request (#1238)** until its text changes and it is processed again. If that processing fails, it stays held back.
- **Base image:** Chainguard Python refreshed (#1151).

## 0.9.11 — a plan cannot change under a run (2026-12-23)

- **A plan no longer changes while a run or a live emit is working on it (#1234, #1230, #1223, #1209, #1205).** Re-gate, waive, access approval, approve, reject, discard and emit answer 409 during a run; outcome events are merged and the response says `recorded`; an emit that loses its lease stops; a refused stage setup is retried. A crashed emit, setup or poll can keep its job row for up to 30 minutes.
- **Admission and leases (#1199, #1188, #1168).** Cancelled callers neither exceed the cap nor leave a slot held, and the lease is renewed until the worker ends.
- **Overlapping writes are kept (#1208, #1222)** in `projects.json` and in the auto-fix queue.
- **Approved artifacts (#1197, #1115).** A one-line backtick code span no longer opens a code fence, and a killed pod no longer blocks an intake for 30 minutes.
- **Local token refresh refuses SSO-linked accounts (#1196).**
- **New:** plan sources can be switched per project (#1124), private GitHub repositories are cloned with the pod's token (#1190), and an organisation context pack in the Decompose prompt, off unless `PFACTORY_ORG_CONTEXT` is set (#1198).
- **The runtime moves to Python 3.15 (Factory#4000)**, and a changed base image is built in the required job.
- Raw HTML in Markdown no longer crashes the page (#1226).
- Dependencies: redaction and repository targeting re-vendored from the hub (#1228, #1235), authlib, parse5, http-cache-semantics, es-toolkit and vite updated (#1220, #1233, #1213), `claude-agent-sdk` 0.2.144 or newer (#1240), newer baked claude-code, gemini-cli and codex.

## 0.9.10 — verified-email SSO bind, compliance and intake fixes (2026-12-11)

- **SSO binds to an existing account only on a verified email (#1166, #1157).** An unverified email claim can no longer attach an SSO login to an existing account.
- **The compliance lens is more accurate (#1179, #1184, #1185, #1135, #1180, #1183).** Messages "to each other" and "to another user" count as user-to-user contact, system messages to users do not, and everyday words are no longer read as personal data.
- **The intake scan accepts the Nix dotted placeholder inside code (#1181, #1163, #1113).** The angle-bracket system match is documented and pinned.
- **The AI PR review trigger that could not run is gone (#1182, #1169, #1160)**, with the dead PR-review leftovers from the TFactory fork.
- Onboarding progress announces each step to screen readers (#1177, #1176); welcome and onboarding copy describe planning, not building, and project lists show no pod paths (#1175, #1174, #1162, #1116); captions and body text are larger (#1178, Factory#4015).
- The runtime base builds again on Python 3.14, and the root Dockerfile may not touch the package index (#1167, #1172, #1173, Factory#3880).
- Dependencies: cleared P0 supply-chain CVEs (#1164), cross-spawn and typescript-eslint with minimatch 11 (#1170), i18next 26 and react-i18next 16.6.6 (#1171), newer baked claude-code, gemini-cli and codex (#1112).

## 0.9.9 — contract toolchain carries exact versions (2026-11-26)

### Bug Fixes

- **emit (#1154, #1155):** a ranged `requires-python` (for example `>=3.11`) resolves to an exact Python version in the contract's `environment.toolchain`, the newest Nix-cached minor that satisfies it. TFactory verify Jobs no longer fail with `ProvisionError` before running.

## 0.9.8 — QA seeded with a different model than coding (2026-11-25)

### Bug Fixes

- **emit (AIFactory#2233, #1149):** QA is seeded with a different model than coding.

## 0.9.7 — project dropdown no longer clipped (2026-11-25)

### Bug Fixes

- **ui (Factory#3903, #1147):** the top-bar project dropdown is no longer clipped by the top bar.

## 0.9.6 — emit addresses AIFactory by repo (2026-11-24)

### Bug Fixes

- **Plan emit addresses AIFactory by repo, not by PFactory's project id (#1142, #1143).** AIFactory does not know PFactory's project UUID, so a live emit could not find its project. The contract now carries the repo.

## 0.9.5 — plan:write API keys, switcher path, CLI proxy routes, GHCR base (2026-11-24)

### Bug Fixes

- **The API key scope picker offers `plan:write` (#1136, #1137).** A key that can ingest approved plans could not be minted from the UI before.
- The project switcher no longer shows the pod filesystem path (Factory#3887, #1133).
- The top-bar page name is no longer truncated next to the project pill, and the shared shell hub pin is bumped (#1139).

### New Features

- Factory CLI proxy routes under `/api/mcp-stdio` (#1132, Factory#3882, #1134).

### Improvements

- The runtime image builds on a GHCR-hosted base image, so releases no longer depend on Chainguard being reachable (Factory#3880, #1127, #1128, #1129).

## 0.9.4 — one plan set, Plan sources, ingest-approved (2026-11-23)

### New Features

- **Approved intent/spec/plan artifacts can be ingested as a plan session (Factory#3865, #1114).** `POST /api/mcp-stdio/plan/sessions/ingest-approved` (`plan:write`) maps the triple to the plan and one child per step. It works only for a registered project, is deduplicated, and carries signed provenance. Artifact sessions cannot be edited, applied or reprocessed (409).
- **List and Board show one plan set (#1122, #1123).** Both views use the same cards, filters and strip. Registry, Templates and Providers move unchanged to Project Settings → Plan sources (`/p/<slug>/settings/plan-sources`), with deep links.

### Improvements

- The shared Factory shell is re-vendored at hub 3b02535 (Factory#3876, #1126).

## 0.9.3 — shared Factory tokens and shell (2026-11-23)

### New Features

- **The web UI adopts the shared Factory design tokens and shell (Factory#3876, #1120).** The portal uses the common top bar and navigation shared with the other Factory portals, so the suite looks and behaves the same across them.
- Plan actions are scoped by project: plan summaries now carry `project_id` (the one backend change).

### Improvements

- Stale local overrides yield to refreshed server state, and the strip filters only where the board is visible.

## 0.9.2 — projects visible to their org after restart (2026-11-23)

### Bug Fixes

- **The project list was empty in production (#1116, #1117).** The visibility filter hid projects that carried no org id, and the registry was at risk on restart.
  - A startup backfill stamps `org_id` on org-less projects when the deployment has exactly one org. It runs under the shared registry lock with an atomic write, and a bad registry never stops startup. Multi-org deployments are left alone.
  - Legacy projects with the literal `default` org id are repaired the same way.
  - `ProjectAccess` no longer leaks the `default` org for service principals, and intake persists the authorized org on new projects.
- Chart persistence reads `persistence.data`; the chart documents that the data volume is ReadWriteOnce, and the helm tests assert the storage class and access mode.
- The UI shows the version reported by `/api/health`, the runs page is titled "Test runs" (with the pt-BR key), and Add Project opens on the clone tab.

## 0.9.1 — SPA history fallback (2026-11-22)

### Bug Fixes

- **Client routes such as /p/<slug> and /settings load on reload and deep link instead of returning a JSON 404; API, MCP and well-known paths still 404 as before (#1108, #1109).**

## 0.9.0 — per-project authorization and project in the URL (2026-11-22)

### New Features

- **Per-project authorization is enforced on every project path: require_project_role intersects token scopes with project grants (Factory#3857 phase 2, #1099, #1103).**
- **The project lives in the URL: /p/:slug routes, a ProjectBreadcrumb replaces the project dropdown, and a My projects view (Factory#3857 phase 4, #1104, #1105).**

## 0.8.11 — trusted plan submit and issue stage machine (2026-11-20)

### New Features

- **Trusted plan submit over MCP, with approval provenance and no silent re-plan (#1095, #1097).**
- **Issue stage machine: an issue becomes intent/spec/plan on a draft PR with a bound /approve; off by default (#1096, #1098).**

## 0.8.10 — new Claude, Codex and Gemini models; CLI account install fix (2026-11-19)

### New Features

- **The new Claude, Codex and Gemini models are enabled (#1089, #1092).**

### Bug Fixes

- **CLI Update/Install writes into a writable prefix and reports real errors (#1090, #1091).**

## 0.8.9 — plan signature tier and red-team lens fixes (2026-11-19)

### Bug Fixes

- **The plan signature `autonomy_tier` falls back to `hard`, never `unknown` (#1084, #1086).**
- **The red-team review lens no longer flags every plan that says "must not" (#1083, #1085).**

## 0.8.8 — Plan-Slug trailers in the gitops bump (2026-11-18)

### Improvements

- **The deploy bump commit carries the Plan-Slug trailers of the promoted commits (Factory#1958, #1079, #1080).**

## 0.8.7 — plan signature identity and RBAC runbook skill (2026-11-18)

### New Features

- **The plan signature fills originator, agent identity and autonomy tier (#1074, #1076).**

### Documentation

- **rbac-enforce-runbook skill over the existing runbook (Factory#1958, #1075).**

## 0.8.6 — WebSocket reconnect fix and vendored Bitbucket provider (2026-11-18)

### Bug Fixes

- **WebSocket handlers are kept across reconnects (#1070, #1071).**

### Improvements

- **The Bitbucket code provider is vendored from the hub (Factory#3776, #1067).**

## 0.8.5 — cfactory source channel and WS failure logging (2026-11-18)

### Bug Fixes

- **Plan ingest accepts cfactory as a source channel and logs rejections (#1065).**
- **WS key and org-lookup failures are logged, and key sockets close on org-lookup failure (#312, #1066).**

## 0.8.4 — string work-item identifier (2026-11-18)

### New Features

- **The work-item identifier is a string end to end (#1061).** PFactory's part of the contract sync that moves runner and contract identifiers from integers to strings (TFactory #3774).

## 0.8.3 — python 3.14 CVE floor in the image (2026-11-17)

### Bug Fixes

- **The image floors python-3.14 at 3.14.10_git20261111-r0 (#1057).** This clears CVE-2026-119170 (HIGH) from the Wolfi base so the image-build scan passes.

## 0.8.2 — memory locking and pool merge, plan signature model routes, provider-protocol callers (2026-11-17)

### New Features

- **Plan signature carries the model route (#1051; Factory#1959).** The signature now records `model_route`, `phase_routes` and the governance_cli fields, and joins a plan to its commit.

### Bug Fixes

- **Memory writes are locked and the pool copy merges (#1052; Factory#389).** A flock sidecar guards `confirmed.json`, `scratchpad.json` and the gotchas files, the pool copy can no longer lower counts or drop trust marks, Graphiti writes get the session cap and unverified marker, and dead-end recall gets a project-directory pool with no cross-project read.

### Improvements

- **Service callers use the provider protocol (#1049; RFC-0022 2b).** `factory-github` is re-vendored; the agent_sandbox `.hub-sha` pin follows hub main (#1048; Factory#3737).
- **The recon argv test cannot block on a git-remote-https grandchild (#1050).**

## 0.8.1 — sandbox git metadata baseline and remote program refusal (2026-11-17)

### New Features

- **Sandboxed git gets a metadata baseline and refuses remote programs (#1038; Factory#3737).** Git run for tasks starts from a pinned metadata baseline, and configuration that would launch a remote or external program is refused.

## 0.8.0 — memory ranking, scratchpad dead ends and promotion gates; org stamp on new projects (2026-11-17)

### New Features

- **Memory ranking, scratchpad dead ends and promotion gates (RFC-0021, #1039; Factory#3765, #3766, #3767).** Retrieved memories are ranked, dead ends are kept in a scratchpad, and promotion into long-term memory passes trust gates.

### Bug Fixes

- **New projects are stamped with the creator's org_id (#1036, #1037).** Closes a tenant-scoping gap on project creation.

### Documentation

- Intent, spec and plan for enforcing RBAC on task routes (#1010, #1035).

## 0.7.2 — token-ceiling terminal status, sandboxed task-route git, CLI pin bump (2026-11-17)

### Bug Fixes

- **A task that hits the token ceiling now ends in a terminal status (#1027, #1026).** Task routes run git through the sandboxed, pinned wrapper, and the remaining unsandboxed git calls, a stale-log gap and an evaluator-test gap are closed (#1029).

### Dependencies

- **Baked agent CLI pins bumped (#1003):** claude-code 2.1.325, gemini-cli 0.68.0, codex 0.169.0.
- **Hub shared packages re-vendored (#1028, Factory#3745).**

## 0.7.1 — review fixes for terminal env, tenant check, memory caps, project env, run guard (2026-11-16)

### Bug Fixes

- **Terminal PTY env no longer carries stripped secrets (#1022, #1016).**
- **`/api/contract-events` resolves the tenant from ingress `X-Tenant-Id`;** a body tenant that differs now gets 403 before any state changes (#1022, #1015).
- **Per-agent memory caps are wired:** coder to the build cap (20), QA to verification (#1022, #1012).
- **A repo `.env` can no longer set an endpoint key** (`GIT_BASE_URL`, `OPENAI_COMPATIBLE_BASE_URL`, ...) when the host already holds the paired credential (#1022, #1004).
- **Run guard no longer halts falsely (#1023, TFactory#1525).** The same-tool halt counts per tool and input signature, so eight different failing Bash calls no longer stop a session; an identical repeated call is still halted at 8. The token ceiling now bounds one run, not the task lifetime.

## 0.7.0 — agent sandbox and env hardening, WebSocket org confinement, memory gates, plan feedback loop (2026-11-16)

### Security

- **Behaviour change: agent children get an allowlisted environment (#997,
  Factory#3708).** Agent children no longer inherit the control plane's
  env (`APP_API_TOKEN`, `APP_JWT_SECRET`, database URL, S3 keys,
  `GITHUB_TOKEN`). A non-secret variable an agent step needs can be
  restored with `PFACTORY_AGENT_ENV_EXTRA=NAME1,NAME2`. The catalog GitHub
  MCP server no longer gets a copy of the pod `GITHUB_TOKEN`.
- **Runner env and project `.env` hardening (#1017, #1004, #1009,
  Factory#3737, #3710, #3709).** Control-plane-only secrets are stripped
  from the runner env, only a named allowlist of project `.env` keys is
  loaded, the shared `agent_sandbox` package is adopted with pinned git
  calls, and the non-dumpable server is re-vendored.
- **Behaviour change: WebSockets are org-confined (#994, #1010, #1007,
  Factory#3679, #3724, #3703).** `/ws/events`, `/ws/logs`, `/ws/progress`
  and per-task sockets check the caller's org memberships.
- **Behaviour change: PTY terminal sessions are bound to their owner and
  project (#1016, Factory#3740).**
- Scoped `acw_` keys are accepted on WebSocket (#991, Factory#312).
- Floor `libexpat1` at 2.10.0-r0 to clear HIGH CVEs (#993).

### New Features

- Plan completion feeds build and test outcomes back into planning (#1015,
  closes #998).
- Originator and agent identity are recorded at intake and emitted in the
  run signature and plan completion event (#1000, #1011).
- Agent anti-loop guardrail, a run token ceiling and configurable max turns
  (#1013, closes #1008).
- Memory: RFC-0021 Phase 1 exact-repeat gate on writers (#992) and Phase 2
  per-session-type caps, `last_confirmed_at` and demotion (#1012).
- Helm chart: alembic hook Job for `migrations.autoApply=false` (#987).

### Bug Fixes

- Memory writers never overwrite session files; novelty gate edge cases
  hardened (#1006).

### Maintenance

- Bump baked agent-CLI pins: claude-code 2.1.319, gemini-cli 0.67.0,
  codex 0.167.0 (#989); GitHub Actions group bump (#995); re-vendor
  `artifact_store` `get_bytes(max_bytes=)` (#1005).
- Hermetic `test_plan_docs_p4` (#1014); PFactory site refresh (#1001).

## 0.6.42 — boot migration lock, worktree resolve by project id, plan-session write org scope, uv CVE floor (2026-10-31)

- **Behaviour change: boot migrations take a Postgres advisory lock (#982,
  closes #981).** On Postgres, `init_db()` runs `alembic upgrade head` while
  holding a session `pg_advisory_lock` on a fixed key, on its own NullPool
  engine, after `SET lock_timeout = '300s'`. Pods that boot together wait
  for each other and apply each revision once (before, two pods could race
  and one failed boot with a duplicate `alembic_version`). A pod that cannot
  get the lock within 5 minutes fails boot loudly and restarts. SQLite and
  `MIGRATIONS_AUTO_APPLY=false` are unchanged.
- **Behaviour change: worktree `resolve-uncommitted` and `resolve-git-merge`
  need `project_id:spec_id` (#984, closes #975).** A bare spec id gets 400,
  and the project is looked up by exact id. The web UI already sends
  `project_id:spec_id`, so its resolve buttons should work again.
  `GET .../worktree/merge-preview`, `/status` and `/diff` now need
  `viewer`, in shadow mode behind `APP_RBAC_ENFORCE_TASK_ROUTES` like the
  other task routes.
- **Behaviour change: plan-session writes scoped to the session's org
  (#985, closes #977).** Every plan-session write route (process,
  suggestions/apply, re-gate, approve, access/approve, waive, reject,
  discard, `DELETE /{id}`, emit, emit-contract) and the MCP `plan_process`
  and `plan_approve` proxies return 404 for another org's session, and
  change nothing. Always enforced for org-scoped `acw_` keys; human callers
  are in shadow mode behind `APP_RBAC_ENFORCE_TASK_ROUTES`. The
  `PFACTORY_MCP_SECRET` RPC path stays a service principal (documented).
- **Security: `uv>=0.13.6-r1` floor in the image (#983)**, past
  CVE-2026-111943 (HIGH) in the Wolfi base, which failed the Trivy P0 gate.
- No new env vars. No new migration.

## 0.6.41 — plan session org scope, merge preview by project id, joserfc CVE floor (2026-10-30)

- **Plan session reads scoped to the caller's org (#976, closes #968).**
  `GET /api/plan/sessions`, `/{id}`, `/{id}/audit-pack` and the stdio MCP
  proxies for the same three. An org-scoped `acw_` key sees a session only
  when the session's org is the key's org; lists leave other sessions out
  and per-session reads get 404. This is always enforced, with the flag off
  too, and org-scoped keys are denied org-less sessions as well. Human
  viewers stay in shadow mode behind `APP_RBAC_ENFORCE_TASK_ROUTES`.
  A session's org comes from the project registered for its repo, stamped
  at intake, or else a write-once lazy stamp.
  **New alembic migration `e5b8c3f1a9d7`** (down `c7e4a2d9b1f3`): adds
  nullable `plan_sessions.org_id`. Additive; applied at boot.
  **Before enforce, every project needs an `org_id`, for humans as well as
  keys.**
- **Behaviour change: `/worktree/merge-preview` needs `project_id:spec_id`
  (#974, closes #969).** A bare spec id gets 400, and the project is looked
  up by exact id. This also fixes the web UI's merge preview, which sends
  `project_id:spec_id` and was broken.
- **Security: joserfc floor `>=1.7.5` (#973)** in
  `apps/web-server/requirements.txt`, past CVE-2026-119283 (HIGH,
  GHSA-jpxq-7h8p-2q76), which fails the Trivy P0 gate. joserfc arrives through
  Authlib, which uses it to verify OIDC ID tokens. Not reachable here: the
  flaw is in `joserfc.jwe.decrypt_json` (JWE General JSON), and the OIDC
  client only verifies compact JWS through `joserfc.jwt.decode`.
- **Docs: S6 enforce runbook (#972, closes #959).**
  `docs/dev/rbac-enforce-runbook.md` covers legacy `acw_` keys with no
  `user_id` before `APP_RBAC_ENFORCE_TASK_ROUTES` is flipped;
  `docs/dev/environment-reference.md` now lists that variable.
- No new env vars.

## 0.6.40 — DB pool caps, repo-scoped correlation keys, MCP read RBAC, remote MCP authz (2026-10-30)

- **Postgres pools capped per pod (#964, closes #961).** Main engine 5 + 3
  (was 5 + 10), JobStateStore and PlanSessionStore 2 + 2 each (were 5 + 5),
  `pool_timeout` 10 s (was 30 s). With the WS relay's 3 connections a pod
  now holds at most 19 connections (was 38). A saturated pool fails fast
  with `QueuePool limit ... timed out`. `/emit` releases its DB session
  before the long emit thread. SQLite URLs keep SQLAlchemy's own pool.
  **New optional env vars** (defaults as above): `DB_POOL_SIZE`,
  `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `JOBSTORE_DB_POOL_SIZE`,
  `JOBSTORE_DB_MAX_OVERFLOW`, `PLAN_SESSION_DB_POOL_SIZE`,
  `PLAN_SESSION_DB_MAX_OVERFLOW`.
- **Behaviour change: correlation keys are repo-scoped (#965, closes #960).**
  A task with an issue but no known repo now gets the synthetic
  `pf-<session_id>` key instead of a bare issue number, so issue n from two
  repos no longer lands on one CFactory work item. A task already in flight
  under a bare number continues on a new card.
- **Read-path RBAC for the stdio MCP proxies and the agent console (#966,
  closes #958).** Per-task MCP reads check `viewer`; MCP list reads drop
  other orgs' projects; plan reads use `PlanAccessChecker("viewer")`. The
  cross-org `acw_` key check is now always enforced (not behind
  `RBAC_ENFORCE_TASK_ROUTES`) on the four reads and the seven task write
  proxies. An org-scoped `acw_` key on an unknown project always gets 404,
  and a project registry read error gets 503 for org-scoped keys (it used to
  fail open). `GET /api/tasks/{task_id}/agent-console/sse` requires
  `viewer`, and console attach/detach audit rows now record the actor.
  Human and same-org role checks stay in shadow mode behind the flag.
- **Behaviour change: `/worktree/diff` and `/worktree/status` need
  `project_id:spec_id` (#966).** A bare spec id gets 400; callers passing a
  bare spec id must send `project_id:spec_id`.
- **Remote MCP authorizes the calling key per tool call (#967, closes
  #946).** Ported to the mcp 2.x lowlevel API (`mcp>=2.0` pinned in
  `apps/web-server/requirements.txt`), so tool calls no longer fail with
  "missing auth context". Each call checks the key owner's org and project
  role (`viewer` for `mcp:read`, `member` for `mcp:write`), and each SSE
  session is bound to the key that opened it. Remote MCP stays off
  (`PFACTORY_MCP_REMOTE_ENABLED`); **once enabled, projects without
  `org_id` refuse owned keys.**
- No other new env vars.

## 0.6.39 — OIDC ID-token hardening, more task RBAC in shadow mode (2026-10-30)

- **Behaviour change: OIDC ID tokens are checked against our own config
  (#956, closes #953).** The callback rejects an ID token whose `iss` is not
  `APP_OIDC_ISSUER_URL` (with or without a trailing slash), whose `aud` does
  not contain our client_id, that has no `exp`, or that is not signed with an
  asymmetric algorithm (RS/ES/PS 256–512). This holds even when the IdP's
  discovery document advertises another issuer or HS256. **Azure AD v1
  setups using `login.microsoftonline.com/<tid>` must switch the issuer to
  the v2.0 endpoint.** The deployed issuer already matches Keycloak's.
- **Org role checks on more task writes, shadow mode (#957, closes #949).**
  `POST /api/tasks` (body `project_id`), `POST /api/tasks/create-and-run`
  (query), auto-fix config/check-new/start and insights create-task
  (`projectId`), task merge/dismiss/accept-baseline (spec id), the rmux agent
  console attach/detach/WebSocket, and the stdio-MCP task and plan write
  proxies (checked against the `acw_` key's own user and org). All behind
  `RBAC_ENFORCE_TASK_ROUTES` (default off): a denial is only logged
  (`rbac.would_deny`) and audited. The role check now releases its pooled
  connection instead of holding it for the whole handler.
- **Behaviour change in every mode: rmux console sessions are bound to their
  project (#957).** For a non-service caller, an attach, detach or WebSocket
  whose `project_id:` prefix is missing or does not match the session's
  project gets a 404, so one project's console cannot reach another's.
- **Security: Authlib floor raised to `>=1.9.1` (#952)** in
  `apps/web-server/requirements.txt`, past CVE-2026-96760 (CRITICAL),
  CVE-2026-114615 and CVE-2026-114616. The image already resolves the latest
  release; the floor stops a resolver from settling on a vulnerable one. Not
  reachable in this code: the OIDC client verifies ID tokens with joserfc,
  and nothing calls `authlib.jose`.
- **Security: Docker runtime floor `py3-pip-wheel>=26.2.2-r1` (#955)** for
  CVE-2026-114613 (msgpack vendored in pip's wheel). Not reachable: nothing
  imports msgpack or runs pip at runtime.
- CI: GitHub Actions group bump (setup-python 7.1.0, setup-uv 10.3.2,
  codeql-action 4.39.1, docker/login-action 4.7.0) (#954).
- No new env vars.

## 0.6.38 — acw_ key scopes capped, task route RBAC in shadow mode (2026-10-27)

- **Behaviour change: `acw_` key scopes are capped by the owner's org role
  (#945, closes #940).** At mint, an API key cannot mint another key (403),
  and an owner below `member` (viewer or unknown role) may only request
  `mcp:read` (403 otherwise). At auth, on every call a key's scopes are capped
  by the owner's current membership role in the key's own `org_id`: no
  membership there means the key is rejected, a demoted owner keeps only
  `mcp:read`. This applies to remote MCP, the stdio-MCP proxy and REST, so a
  removed or demoted owner loses access through their keys. Prod has no
  `acw_` keys yet, so no live key changes behaviour.
- **Postgres:** API key `expires_at` and `last_used_at` are stored as naive
  UTC; asyncpg rejected the timezone-aware values, so minting a key with an
  expiry failed on Postgres.
- **Org role checks on task and plan-pipeline write routes, shadow mode
  (#950, closes #939).** 39 write routes (task start/stop/edit/delete, plan
  approve/reject, worktree merge/PR/discard, plan-pipeline writes) now run an
  org role check (member, or viewer for log watch). New env var
  `RBAC_ENFORCE_TASK_ROUTES`, **default off**: the check only logs
  `rbac.would_deny` and audits the would-be denial (`details.shadow=true`);
  responses do not change. Set it to `true` to enforce (403). Same flag name
  as TFactory, so gitops can flip both together.
- New env var: `RBAC_ENFORCE_TASK_ROUTES` (default off).

## 0.6.37 — MCP keys checked, audit export gated (2026-10-27)

- **Behaviour change: `acw_` API keys now authenticate on the stdio and remote
  MCP paths (#938, closes #937).** The MCP key lookup read a column `ApiKey`
  does not have, so every real key failed with a 500. It now applies the same
  rules as the REST path: a key whose `expires_at` is past is rejected, and a
  key whose owner is missing or deactivated (`User.is_active` False) is
  rejected. Keys that used to fail on MCP will start working. REST auth is
  unchanged.
- **Behaviour change: `GET /api/audit/export` requires org admin (#942,
  closes #941).** With `org_id`, the caller needs `admin`/`owner` in that org
  (from the DB membership row, never the JWT); an `acw_` key may export only
  its own org. Without `org_id`, only a service principal (legacy API token,
  or `DISABLE_AUTH` dev) may export; other callers get 403. No known caller
  uses the unscoped form.
- No new env vars.

## 0.6.36 — postcss-selector-parser patched (2026-10-27)

- **postcss-selector-parser overridden to ^6.1.5 (Dependabot alert #71,
  #934).** `@tailwindcss/typography` pins 6.0.10, which parses some selectors
  in quadratic time (CPU exhaustion). A root `overrides` entry moves it to
  6.1.5; typography moves 0.5.19 → 0.5.20 within its range. No behaviour
  change and no new env vars.

## 0.6.35 — Signed contracts, a valid handback and an authenticated completion webhook (2026-10-26)

- **Optional Ed25519 contract signature, warn-only (TFactory#1432, #929).** If
  `PFACTORY_CONTRACT_SIGNING_KEY__<KID>` is set, the emitted contract also
  carries `approval.pubkey_signature` next to the HMAC signature. No key is
  configured yet, so nothing changes today. A bad or ambiguous key logs the
  exception type only and leaves the contract as it was. New dependency:
  `cryptography>=42` (already installed transitively).
- **The handback sender sends a valid triage block (#928, #930).** The
  `apply-correction` POST to AIFactory now carries `triage`
  (`handback-triage-1`), `confirm: true` and `Authorization: Bearer <token>`
  (`PFACTORY_AIFACTORY_API_TOKEN`, then `APP_API_TOKEN`, then
  `PFACTORY_MCP_SECRET`), sent only to the `PFACTORY_AIFACTORY_API_URL`
  origin. Sending stays off by default (`PFACTORY_HANDBACK_SEND`).
- **The completion webhook authenticates to CFactory (CFactory#501, #931).**
  Completion events to CFactory `/api/events` send
  `Authorization: Bearer $APP_API_TOKEN`, only to the configured webhook's
  origin. CFactory accepts events with or without it until its enforce flip.
- **Baked agent-CLI pins bumped (#927).** claude-code 2.1.310, gemini-cli
  0.65.0, codex 0.164.0.

## 0.6.34 — The drain waits for every running task, in the chart too (2026-10-24)

- **The drain counts running agent processes, and the chart drains (#922,
  #924).** `/api/drain` now holds while an agent subprocess runs, not only a
  run lease. The Helm chart ships the preStop drain with a 1800s grace period,
  behind `drain.enabled` and `drain.maxWaitSeconds`.

## 0.6.33 — The backend services invariant companion registers again (2026-10-24)

- **The migration no longer shadows the backend `services` package (#911,
  #917).** Its `sys.path` insert was one directory off, so the invariant
  companion for the backend services failed to import at startup and never
  registered.
- **The runtime image clears two new HIGH CVEs (#918).** npm's vendored
  `undici` moves to 6.29.1 (CVE-2026-109869) and apk floors pull
  `libbrotlicommon1`, `libbrotlidec1` and `libbrotlienc1` to 1.2.0-r7
  (CVE-2026-111497). The web frontend's `zod` moves to 4.6.6.
- **`GET /api/drain` reports whether the pod still holds a run (factory-gitops#303,
  #920).** 200 `{"held":0}` when idle, 503 `{"held":n}` otherwise; public, for a
  preStop hook.

## 0.6.32 — Insights chat keeps every message across pods (2026-10-23)

- **Insights chat sessions are no longer cached per pod (#912, #913).** Every
  load reads the session file on the shared volume, so with two replicas no
  message, rename or model change is lost. The reply re-reads the session
  before it saves, and session files are written atomically.

## 0.6.31 — Task logs and board status work from any replica (2026-10-23)

- **Task logs live in Postgres (#829, #904).** `GET /api/tasks/{id}/logs` reads
  the shared store first and falls back to the spec files, so any replica can
  serve it. Rows are pruned after `PFACTORY_TASK_LOG_RETENTION_DAYS` (default
  90). Adds migration `b3d9e1f7a5c2`.
- **Board status, phase and progress live in Postgres (#905, #908).** A replica
  without the task's spec directory shows the same status, phase, subtasks and
  progress as the owning pod. The row is written on every status change,
  archive, recover, plan-review hold and worktree sync. Adds migration
  `c7e4a2d9b1f3`.
- **The MCP logs proxy no longer returns 500 (#906, #907).** It stopped passing
  `tail`, which `get_task_logs` never accepted.
- The stale-ingest sweep ends orphaned `job_states` rows (#901, #902).
- Cost routing keeps `routing.requested` and `routing.overrides` (#895, #898).

## 0.6.30 — WebSocket events reach every pod, and routing keeps what a contract pins (2026-10-22)

- **WebSocket events are relayed between pods through Postgres (#804, #833).**
  A client connected to one replica now sees events raised on another. A failed
  `LISTEN` closes the relay connection, and the oversized-drop warning is
  deduplicated (#884, #886).
- **Cost routing keeps a contract's pinned model and declared class (#830,
  #893).** A pinned role skips router selection and the rationale records "pin
  honoured". A declared class weaker than the scored one is not applied.
- **An unavailable model is no longer a routing candidate (#826, #890).**
- **Plan sessions:** an ingested session that nobody processes is discarded
  after a TTL, so it stops counting as queued (#808, #894). A session deleted on
  one replica can no longer be brought back by another (#828, #889).
- **The TFactory block reports `language_source: detected | default` (#824,
  #892),** so a python fallback is visible as a default. Additive; routing is
  unchanged.
- **The image stops asking apk to remove `py3-pip-wheel`** (python-3.14
  depends on it) and asserts that the pip packages are really gone
  (TFactory#1350, #891).
- Pre-commit skips docker-marked tests (#840, #888). Dependency bumps: vite
  7.3.7 (#880), vitest and `@vitest/mocker` (#887).

## 0.6.29 — security floors and dependency refresh (2026-10-21)

- **The runtime image clears three new HIGH CVEs (#879).** apk floors pull
  `curl` and `libcurl-openssl4` to 8.23.0-r0 (CVE-2026-92392) and
  `ca-certificates-bundle` to 20260909-r3 (CVE-2026-111943).
- The baked agent CLIs are bumped: claude-code 2.1.303, codex 0.163.0,
  gemini-cli 0.64.0 (#845).
- Language reconciliation no longer matches inside other words, ALL-CAPS
  acronyms or two-letter tokens, and recognises cargo, flask, maven and
  django again (#835, #827).
- Mermaid 12 and katex 0.18; diagrams keep the mermaid 11 look with
  `look: 'classic'` and `layout: 'dagre'` (#851).
- `/api/ready` is single-flight with a timeout, and the invariant timer period
  has a floor (#877, #874).
- The emitted-epic correlation key is scoped to the repo (Factory#1775, #878).
- Dependency bumps: dompurify 3.4.17, brace-expansion, source-map-js 1.2.2,
  seven GitHub Actions (#844, #849, #850, #852).

## 0.6.28 — runtime invariants on by default (2026-10-15)

- PFactory's copy of `extension-registry.json` is now drift-checked against
  the hub at the pinned `HUB_SHA`, in the same CI step as the control catalog
  (Factory#1709). The registry decides which review lenses and runtimes are
  switched on, so a silent difference would change which checks run.
- **Runtime invariants are on by default (#865).** Every package under
  `apps/backend` and `apps/web-server` now declares its invariants in a
  `_invariants.py` companion, and the ownership checker finds packages by
  itself instead of a hand-written list (#864). The service runs the
  non-critical checks on a timer (`APP_INVARIANTS_PERIOD_SECONDS`, default
  300); each violation logs at error level and increments
  `factory_invariant_violations_total{service,package}`. `GET /api/ready`
  runs the critical checks and returns 503 with the failing names, otherwise
  200. No check is critical yet, so it returns 200, and the readiness probe is
  unchanged (factory-gitops#283). `FACTORY_INVARIANTS=0` turns them off.
- A plan status that is terminal or unknown is never rewritten by the scripts
  (Factory#3589).
- A failed end is persisted when the run monitor is interrupted (#863), and a
  failed session is saved when `process()` raises (#862).
- A stage's status fails when its task is cancelled (#860), and
  `lane_progress` is derived from the task status on read (#861).
- All six test lanes run on TFactory's runner images; PFactory's copies are
  gone (Factory#1003).
- The factory-github drift check runs on every PR (Factory#3585).
- `factory_common`'s `http` and `url_safety` are re-vendored from the hub
  (#847).

## 0.6.27 — governance in the run signature (2026-10-14)

- **The run signature records governance (Factory#1961).** `<slug>.run.json`
  is now `signature_schema: 2`. It adds flat keys, and no existing key changes
  meaning:
  - `risk_class` and `risk_class_basis`;
  - `autonomy_tier` (the RFC-0011 label) and `autonomy_verdict` (the RFC-0014 scorer), kept apart;
  - `data_classification` and `data_classification_basis`;
  - `approved_by` and `approved_at`;
  - `controls`, `controls_basis` and `control_catalog_version`;
  - `change_id`, `originator`, `agent_identity` and `model_route`, which stay `null` until their source exists.

  A value the run could not establish is `"unknown"` or `null`, never a
  believable default. `risk_class` is never `"low"` by default, and
  `data_classification` is only ever `Regulated` or `unknown`. An approver is
  named only while the approval still matches the plan text. `controls` lists
  the control domains this run's gates engaged, using ids from the hub's
  `apis/control-catalog.json`, which is vendored and drift-checked.
- `python -m plan.governance_cli --root <docs dir> [--control ID] [--tier T]
  [--since YYYY-MM-DD] [--json]` answers "which plans engaged control X, at
  what tier, approved by whom". It always prints how many rows it scanned, how
  many had a signature, how many were schema-1 and how many had none, so an
  empty answer is never silent.
- A cloud access action is required only when the plan targets that cloud
  (#839).
- The image replaces npm's vendored `brace-expansion` and `undici` (#843).

## 0.6.26 — running-tasks endpoint reachable; plan-session delete (2026-09-29)

- **`GET /api/tasks/running` works (#825).** The tasks router's `GET
  /{task_id}` was mounted first and caught `/running`, which answered 400 in
  the real app. The execution router is now mounted first, and an app-level
  test pins the order.
- A terminal plan session can be deleted, and discarded sessions are no
  longer listed (#798).
- Spec language detection resolves by signal strength, not list order
  (#801), and weak language tokens need evidence, not just adjacency (#827).
- Chainguard python base bumped to `8772916` (#790), and the baked agent CLI
  pins bumped: claude-code 2.1.283, gemini-cli 0.61.0, codex 0.158.0 (#789).

## 0.6.25 — running work is visible and stoppable from any replica (2026-09-29)

- **Running tasks, insights replies, changelogs and PR reviews are shared
  across replicas (#805).** Each used to be tracked only in the memory of
  the pod that started it, so another replica reported it idle, allowed a
  duplicate start, and could not stop it. A new `run_leases` table
  (migration `a8d3e6b2c9f4`) records which replica owns each run, renewed
  on a heartbeat:
  - status and running lists see every replica;
  - a duplicate start gets 409 (changelog: "already in progress");
  - a stop sent to another replica becomes a stop request that the owner
    carries out within one heartbeat;
  - a replica that dies stops claiming its runs within one TTL.

  It is tuned by `PFACTORY_RUN_LEASE_TTL_SECONDS` (60) and
  `PFACTORY_RUN_LEASE_HEARTBEAT_SECONDS` (15). With one replica, behaviour
  is unchanged.
- A passing deployment-pipeline gate reports what it found (#797).
- Four compliance-review escapes accept inflected wording (#800).
- The pre-commit hook finds the backend venv from a git worktree (#796).

## 0.6.24 — email OAuth state shared across replicas (2026-09-29)

- **An email OAuth connect works whichever replica gets the callback (#807).**
  The Outlook or Gmail connect state lived in the memory of the pod that
  started the flow, so a provider callback that reached another pod was
  rejected as invalid or expired. It now lives in `oauth_connect_states`
  (migration `f2c7a9d4e1b3`) and is consumed with one `DELETE ... RETURNING`:
  single-use across pods, and bound to its provider (a Gmail state no longer
  completes the Outlook callback).
- **The portal's GitHub CLI sign-in refuses when PFactory may run as several
  pods (#807).** `gh auth login` writes its credential on the pod that ran it,
  so with `PFACTORY_REPLICA_COUNT` above 1, `/api/github/auth/start` refuses
  and points to `GITHUB_TOKEN` in the Secret. With one replica: unchanged.
- Docs: `PFACTORY_REPLICA_COUNT` and `PFACTORY_REQUIRE_SHARED_STORE` in the
  environment reference.

## 0.6.23 — audit hash chain holds under concurrency (2026-09-29)

- **Concurrent audit writes no longer fork the hash chain (#806).** The chain
  head was read with no lock, so two requests (or two replicas) could link to
  the same row. On Postgres, every audit write and the GDPR re-chain now take
  one transaction-scoped advisory lock. The chain is ordered by a new
  `audit_logs.chain_seq` column (migration `e5b8c3f1a7d2`) instead of
  `created_at`, the transaction start time. `chain_seq` is not hashed, so
  existing chains still verify. Exports carry `chain_seq`; in CSV it is the
  last column.
- **Background audit rows join the chain (#806).** `log_audit_event_bg`, the
  path the MCP write routes use, wrote rows with no `prev_hash`. It now uses
  the same write path as every other audit event.
- The KMS root-rotation runbook (`python -m server.crypto rotate-root`) runs
  in the shipped image (#781).
- The pre-commit hook gates the same packages as CI and says which half of the
  ratchet ran (#786).
- Internal: the `attach_session_store_after_migrations` alias is removed
  (#792).

## 0.6.22 — durable job-state store after boot migrations (2026-09-28)

- **A pod that migrates on boot now gets the durable job-state store without
  a restart (#777).** This is the job-store half of #774. Before this fix, a
  boot that created `job_states` ran with in-memory admission and wrote no
  durable job-state rows until the pod restarted, so its queue was invisible
  to the KEDA scaler. The post-migration hook is now
  `attach_stores_after_migrations`. The old name stays as an alias until
  after this release (#792). On a deploy that creates `job_states`, look for
  "plan state attached to the durable job-state store after boot migrations
  (#777)".
- The secrets acceptance tests name the sync Postgres driver instead of
  taking SQLAlchemy's default (#780).
- GitHub Actions dependencies bumped (#776).

## 0.6.21 — shared session store fixes (2026-09-26)

- **Three production stale reads in shared-store mode are fixed (#779).**
  Since 0.6.20, PFactory runs with the shared Postgres session store, where
  every read returns a fresh copy:
  - the GitHub PR plan-review comment reported no gate result (it rendered
    the pre-processing copy);
  - the MCP task-contract tool said "task contract could not be built" even
    when it had built one;
  - every MCP read tool looked up sessions in the per-pod cache, so with
    several replicas it missed sessions created on another pod.
- **A pod that migrates on boot now uses the shared store without a restart
  (#774).** Previously the first boot after a migration ran per-process until
  someone restarted it. `PFACTORY_REQUIRE_SHARED_STORE=1` now refuses after
  migrations, not at import. On a deploy that carries a migration, look for
  the log line "plan sessions attached to the shared store after boot
  migrations (#774)".
- **Tests now exercise shared-store mode for real (#779).** The Postgres
  suite migrates first and isolates each test; before this, it ran
  per-process by accident of test order.
- Chainguard python base bumped to `2d5551e` (#775).

## 0.6.20 — plan sessions shared across replicas; skill lane; planning i18n (2026-09-23)

- **Plan sessions are shared across replicas (#755, #757).** With
  `DATABASE_URL` set and `alembic upgrade head` applied, sessions are read and
  written through a shared Postgres store, and ids are allocated atomically
  (no `NNN-slug` collisions). Without it, the per-process path is unchanged,
  and it now logs an ERROR when `PFACTORY_REPLICA_COUNT>1`
  (`PFACTORY_REQUIRE_SHARED_STORE=1` refuses to start instead). The session
  counter continues from the highest stored number after the migration
  (#761, #767), and the chart's `plan.replicaSignal` lets the guard see the
  autoscaler's ceiling (#764).
- **One emit per session and no lost session writes across replicas (#758,
  #771).** A live emit takes a lease on the session row
  (`PFACTORY_EMIT_LEASE_TTL_SECONDS`, default 1800); a second concurrent emit
  gets **409**. Session writes are compare-and-set on a new `version` column,
  so a stale copy can no longer undo a newer approval or discard (**409**,
  retry). Migrations `c9f2a6d1e483` and `d4a7e2b9f1c6` must be applied
  (`alembic upgrade head`). The KEDA one-replica pin stays in place; lifting
  it is a separate step (see `guides/shipping.md`).
- **Emit saves issue numbers as they are created and runs off the event loop
  (#725).** A liveness probe no longer kills a pod mid-emit.
- **Emit attaches the registry's matching skills to the contract (#687).** A
  missing skills catalogue is reported as unavailable, not as read (#763).
- **Planning UI localised:** PipelinePanel, EnrichmentPanel and PlanUploadForm
  (#734).
- **Plan-session routes reject unknown body fields with 422 (#671).** Every
  JSON body under `/api/plan/sessions` now forbids fields it does not declare.
  Previously `POST /process` with `{"repo", "base_ref"}` returned 200 and a
  complete greenfield plan, because those fields belong on `/ingest-text` and
  were silently dropped. **Behaviour change:** a client that sends extra keys
  now gets a 422 naming the field; drop the key (it was never read).
- Review: authenticated/unauthorised phrasing counts as auth in both lenses
  (#670), and the compliance lens is marked mandatory in the registry (#682).
- Decompose recognises OS-floor phrasing as covering min-os-versions (#678).
- Triager `committed_count` counts what was committed, not what was accepted
  (#662); a skipped git write now counts as undelivered (#762).
- MCP reads and writes the web server's `projects.json` shape (#668).
- Docker: the no-op apk upgrade layer is dropped (#733). The docker gates keep
  a refusal a refusal on 5xx/429 digests (#749) and skip the multi-arch check
  when the registry never answers (#744).
- CI and deps: digest auto-merge is disarmed when a Dependabot PR is retargeted
  off dev (Factory#1710, #741); `kotlin.yaml` re-vendored (Factory#1712, #743);
  hub pins refreshed to `5477f12a` (#752, #754); chainguard/python base
  `c9be3f0` (#747, #756); agent-CLI pins (claude-code 2.1.278, gemini-cli
  0.60.0, codex 0.155.1); github-actions, vitest and js-yaml bumps.

## 0.6.19 — runtime Node from the official image; base-image bumps auto-merge (2026-09-18)

- **The runtime image's Node can no longer outrun its glibc (Factory#1710).**
  apk `nodejs` is rebuilt on the rolling Wolfi index against the newest glibc,
  while the chainguard base pins glibc exactly in `/etc/apk/world` and apk deps
  are unversioned sonames. apk Node needed exactly the image's `GLIBC_2.44`,
  with zero headroom; that broke every PR on 2026-09-03 (#674). Node now comes
  from the official `node:26` image (`.nvmrc`), which needs `GLIBC_2.28`, and a
  build-time guard fails on `.nvmrc` drift. (#732)
- **Green Dependabot base-image digest bumps merge themselves (Factory#1710).**
  Digest bumps sat unmerged for weeks, which is the window in which the glibc
  break recurs. Auto-merge is enabled only for Dependabot docker PRs that touch
  only Dockerfiles; required checks still decide. Verified live. (#735)
- Chainguard python base bumped to `075c08a` via that auto-merge. (#666)
- Also in this release, previously unversioned on `main`:

- **Starting a task with auto-continue off no longer crashes it, after the agent
  has already spawned (#599).** The human-review gate -- `spec_dir`,
  `require_review`, and the `--force` decision -- sat one indent level too deep,
  inside `if auto_continue:`. Nothing about reading `task_metadata.json` depends
  on auto-continue; the block had drifted under the two-line `if` above it.
  `auto_continue` is a client-supplied API field, so `POST` with
  `"auto_continue": false` reached a `spec_dir` read ~280 lines later, outside
  the block, and raised `UnboundLocalError` -- *after* `create_subprocess_exec`
  had returned. The caller was told the task failed while an orphaned agent
  process kept running against it. Two quieter casualties shared the block:
  `--force` was never decided on that path, and `_write_skill_context` never
  ran, so a task's selected skills were silently dropped.
- **A credentialed git argv no longer reaches the log files (#599).** `_run_git`
  logged the full argv on its `not credentialed` branch, and on a credentialed
  call the argv carries the PAT-bearing fetch URL. Driving the real logging
  pipeline wrote `https://oauth2:<PAT>@host/...` to a DEBUG line in
  `server.log`, and this fleet forwards application logs off-host. Reaching it
  required a call site to pair a credentialed argv with `credentialed=False` --
  none does today, but the safety of the line depended on seven call sites
  setting a boolean correctly by hand, twice within three lines of the URL that
  carries the token. The argv is no longer logged on either branch, and the
  logged subcommand is now a module constant rather than a value derived from
  the argv, so the guarantee is a property of the code. The credential is still
  present in the child process argv (`ps`/`/proc`); removing it entirely is
  #602.
- **A plan whose worked example contradicts its own invariant is now blocked
  (#402).** A plan that states an invariant in one section and violates it in the
  worked example three paragraphs down is not a specification, it is two. A human
  reviewer skims past it; a coding agent implements the example. The gate reads
  both and refuses the plan rather than letting the contradiction become a defect
  downstream.
- **Plan review publishes the per-lens verdict, not just `gates_passed`
  (CFactory#245).** Review runs several lenses and was collapsing them to one
  boolean, hiding the only thing a reviewer needed: a plan can be sound on
  structure and wrong on testability. The cockpit can now disable Approve on a
  gate-blocked plan and name the lens that blocked it.
- **Acceptance criteria that wrap across lines keep their continuation (#510).**
  A wrapped criterion was truncated at the wrap, so the second half vanished
  silently between ingest and plan. Verified before and after on the identical
  brief.
- **Reconnaissance mines C#, Kotlin, PHP, Swift and C/C++ paths.** Code-aware
  planning only helps for languages the recogniser can see; those stacks were
  falling back to generic advice on brownfield work.
- **Child-task synthesis aims at the right target.** The CI/CD child was scoped
  to the whole pipeline rather than the delta the change touches, and the testing
  child was pointed at a design document instead of at test files. Both produced
  plausible work aimed at the wrong place.
- **Knowledge grounding is scoped to the dimensions a plan actually has.**
  Enrichment was being applied to dimensions the plan never mentioned, producing
  confident additions about absent topics.
- **Two security criticals closed, with the analysis made barrier-aware (#505,
  #517).** A command-injection path and an SSRF path. Stock queries do not
  understand the project's own sanitisers, so a guarded path still reports as
  vulnerable and a real fix cannot be told from a suppression. The
  command-injection work was verified against a positive control, because a query
  that reports nothing is indistinguishable from one that finds nothing. The SSRF
  fix also cleared an email address being written to the logs in plain text.
- **A pull-request body that says it does NOT close an issue must not close it
  (#520).** GitHub's own parser fires on a closing keyword even inside a negation,
  and the default branch here is `dev`, so the phrasing closed a live issue twice.
  Write "does not resolve the backlog for" — one intervening word defeats both
  parsers.
- **Runner images are published, signed, and actually used (#493).** The default
  runner image pointed at an image the pipeline did not build, so CI was green
  while testing something other than what was published.
- **Things that looked like controls and were not.** A pod-disruption budget
  allowing zero disruptions blocks maintenance and protects nothing; a pre-commit
  hook was rewriting files with an unpinned formatter; a test was writing a fake
  "gate skipped" notice into the real CI job summary. None were reported as bugs,
  because each one went green.
- **90 type errors cleared across two rounds, split by kind.** Most were
  suppressions and annotation debt; a handful were genuine defects including a
  wrong signature, invisible inside a pile everyone had learned to scroll past.
- **OTLP tracing, claimed only once a span landed (Factory#516).** The first
  attempt instrumented an application that was not the one serving requests, and
  the startup probe blocked startup for twenty seconds waiting on the collector -
  an availability regression introduced by an observability feature.

## 0.7.0 — code-aware planning over existing repositories (RFC-0010) (2026-06-18)

- **PFactory now reads the target repo before it plans ([RFC-0010](https://github.com/olafkfreund/Factory/blob/main/docs/rfc/0010-code-aware-planning-and-behavioral-equivalence.md), Factory#105).** A new reconnaissance stage (`plan/recon/`) runs in `process()` between detection and plan-type: it does a **static, read-only** checkout of the target repo (`recon/clone.py` — shallow/single-branch/blobless, git hooks disabled, no submodule fetch, https-only, size/time caps, always torn down; **never executes repo code**), then builds a `RepoMap` (`recon/reconnoiter.py`, reusing the vendored `project/*` detectors) including a static Terraform/Helm/K8s inventory (`recon/iac_probe.py`). `repo`/`base_ref` are threaded from ingest so the stage has a repo to read.
- **Delta-aware, grounded plans.** `recon/delta.py` maps acceptance criteria and child issues to **real files**, so subtasks carry populated `files_to_modify`/`files_to_create`/`patterns_from` and `tfactory.ac_to_code_map` is pre-seeded; the emitted contract gains a `baseline` block (RepoMap summary + blast radius) and `provenance.base_ref`/`baseline_commit`. The planning **language now comes from the repo** rather than plan-text keywords, fixing the wrong-language trap (#585) at the source.
- **`change_mode` + language reconciliation.** `recon/change_mode.py` classifies greenfield/modify/migration from the RepoMap; `recon/language_reconcile.py` + a hard `language-reconciled` readiness check HALT a non-migration spec/repo language mismatch instead of silently producing the repo's language. A new `change-footprint-surfaced` check hard-fails a modify/migration plan whose repo was never read. A stable recon digest folds into the approval hash, so sign-off invalidates on repo drift but stays idempotent on the same commit.
- **Language-migration planning.** `detect/migration_classifier.py` recognises a directional rewrite ("port X from Python to Rust"); `detect/source_inspector.py` extracts the behavioral contract (public API + signatures, tests, import DAG) by AST only; `decompose/migration_planner.py` produces the module map, the golden-corpus manifest (declared by the planner; outputs captured later in TFactory's sandbox), and the `tfactory.equivalence` block. `emit/migration_block.py` records `environment.source_language`/`target_language` + the equivalence lane.
- **Cross-repo schema-drift guard.** The vendored Task Contract schema is now fully synced with the canonical Factory hub copy, and a new CI step (`scripts/check_schema_drift.py`) fails the build if it drifts again (directional subset check). It soft-skips only on a *transient* fetch failure (timeout/DNS), and does so loudly (banner + GitHub `::warning` annotation); a deterministic fetch failure — TLS/certificate error, 404, malformed JSON — fails the gate, because it recurs every run and a silent skip would leave the gate permanently green without ever running (#440, Factory#433).

## 0.6.18 — RFC-0001a evidence gate on plan completion (2026-06-14)

- **A completion event may only claim success if the emit produced evidence (#141, RFC-0001a).** `build_completion_event` (`plan/completion.py`) now inspects the terminal `emitted` status: a plan is only reported as `emitted` if the emit actually created the epic GitHub issue. An `emitted` session with no epic issue number produced no governed work item, so it is downgraded to `failed` with `halt_reason: "no_evidence: emit created no issues"` — no downstream consumer (CFactory observability, AIFactory) renders a plan that created nothing as green. The epic issue number is the minimal proof; the event carries an additive `evidence` block `{proof_kind: "issues", epic_issue, child_count}` on every `emitted` path (a single-issue plan may legitimately have no children). Additive and optional — consumers that don't read `evidence` keep working. Pairs with the planner prompt change (#140) that asks the LLM to surface evidence and red-flags during decomposition.
- **The evidence gate no longer fails a successful trusted-plan handoff (#143).** #141 downgraded any `emitted` plan with no GitHub epic to `failed` — wrong for the trusted-plan / contract-sync path, where `emit-contract` signs the Task Contract straight to AIFactory and starts the build, creating **no GitHub issues by design**. The gate ignored `session.aifactory_task_id` (the started build, which is the evidence), so every issue-less contract hand-off surfaced as a false `plan stage status='failed'` anomaly in the CFactory cockpit even though the plan passed all gates and the build was running. Now a present `aifactory_task_id` counts as evidence (`proof_kind: "contract"`); a truly empty emit (no epic AND no build) still downgrades to `failed`.
- **Pin `fastapi==0.136.3` / `starlette==1.3.1` (#143).** PFactory was unpinned at `fastapi>=0.109.0`, so CI pulled `0.137.0`, which breaks route introspection (`prometheus get_route_name` → `_IncludedRouter` has no `.path`) and failed 51 route tests; it would also 500 every `/api` route on a fresh deploy. Same regression + pin TFactory and AIFactory shipped — closes it fleet-wide and shields PFactory's next image rebuild.

## 0.6.17 — security hardening: shell-AST allowlist, fail-closed MCP/boot guard, named-CVE CI fix (2026-06-13)

- **Replace the regex command allowlist with a real shell-grammar parser (#133, issue #129).** `security/parser.py` extracted commands with a regex, which never looked inside `$(...)`, backticks, or pipes — so `echo $(curl http://169.254.169.254/...)` was seen as just `echo` and the nested `curl` ran unchecked (an IMDS/secret-exfil path). The new `bashlex` AST walker surfaces every nested command to the allowlist; `PFACTORY_STRICT_COMMAND_PARSING=1` fails closed on unparseable input. 113 security tests pass. Defense-in-depth alongside the OS-sandbox work (Factory#42 / AIFactory#363).
- **Harden `copilot-plan-review.yml` against the CVE-2025-66032 authorization-bypass pattern (#131).** Replaced the `github.actor == 'copilot-swe-agent[bot]'` suffix-trust check with an identity/membership gate (a `[bot]` suffix is a label, not an identity); removed `--allow-all-tools` over untrusted PR content; moved untrusted `github.event.*` fields into `env:` bindings to defang script injection.
- **Fail closed on the exposure surface (#131).** `/mcp` now returns 401 when `PFACTORY_MCP_SECRET` is unset outside dev (was open by default); a CORS guard rejects wildcard origins when credentials are present; and the server refuses to boot when `DISABLE_AUTH` is true on a non-loopback host. Opt-outs are explicit and documented for dev/CI.
- **Keep the suite green after the boot guard (#132).** The pytest harness legitimately boots `DISABLE_AUTH` on an isolated runner, so the boot guard exempts the test harness specifically while staying live everywhere else.
- **Finish the Magestic AI → PFactory rebrand (#134, issue #130).** User-facing strings only — identifiers and paths left untouched. Also published a reviewed list of inherited skeleton routers as prune candidates.

## 0.6.16 — pin the build model via PFACTORY_EXECUTION_MODEL (Gemini selection) (2026-06-11)

- **`PFACTORY_EXECUTION_MODEL` env override for the contract's execution model (#71 Phase 3).** `build_execution` hardcoded the model per complexity (`simple→haiku`, `standard→sonnet`, `complex→opus`), all of which infer the `claude` provider — so a signed contract could never tell AIFactory to build on Gemini. Now, when `PFACTORY_EXECUTION_MODEL` is set (e.g. `gemini-2.5-pro`), it overrides the per-complexity default; the provider is still inferred from the final model id (`gemini-*` → antigravity). Unset → unchanged behavior. This lets a PARR run target Gemini end-to-end through the trusted-plan fast path.

## 0.6.15 — 3-stage TFactory-style planning rail + live auto-refresh (2026-06-10)

- **Planning board is now three stages, on the shared factory-cockpit brand
  language.** The transient *In Progress* / *AI Review* columns are gone — a plan
  only flashes through those sub-states during `process()`, so they now fold into
  **Plans ready**. Board + rail read **Plans ready → Human Review → Done**. The
  shared `PipelineRail` gained an optional `stages` prop, so the AIFactory task
  board keeps its five stages untouched.
- **Rail restyled to match the TFactory pipeline:** larger ring medallions,
  larger accent-coloured stage labels, bigger icons and count badges, wider
  connectors. "Plans ready" goes vivid yellow.
- **Keep-alive.** The WebSocket manager now pings `/ws/events` every 25s so the
  live board stays warm through idle-timeout proxies (cloudflared / load
  balancers) — the backend already replies `pong`.
- **Auto-refresh.** The planning board converges on its own: a quiet 20s poll
  (no spinner flicker, paused while the tab is hidden) plus plan-session refetch
  on WS reconnect and tab-visible, mirroring the existing task self-heal.
- **Auto-surface new tasks (#113).** A task started *outside* the current tab
  (API, cross-service handoff) now appears on the board live — an unknown
  `task:*` event for the selected project triggers a single `loadTasks`. Mirrors
  AIFactory PR #516.

## 0.6.14 — Plan → documentation emit (gated, off by default) (2026-06-10)

- **Plans can now be exported as documentation.** An approved plan renders to
  Markdown/TechDocs and is published to the repo by default, plus optionally to
  Backstage and/or Confluence — indexed in a `registry.json` keyed by the plan's
  `correlation_key`, so the doc sits next to the epic it came from.
- **New "Documentation Targets" Settings section** to manage Backstage /
  Confluence connections (API token encrypted at rest, reachability Test,
  enable-by-default), backed by `/api/docs-targets` and a per-user
  `docs_target_connections` table (migration `d4a7c1e6b9f2`, additive).
- **Cross-factory memory read:** new `pfactory_resolve_plan_doc` tool on the
  `/mcp` JSON-RPC surface resolves a plan's doc + dependencies by
  `correlation_key` (the durable complement to the live `pfactory_get_*` tools).
- **Plan-agnostic `emit_bundle` core** factored out so TFactory can publish
  test-result docs through the same targets/registry (tracked in TFactory#341).
- **Entirely gated behind `PFACTORY_DOCS_EMIT` (off).** With the flag unset this
  release is behaviorally inert: it only adds the new (empty) table + dark code
  paths. No change to the running pipeline. Verified end-to-end in CI (docker
  image build, Postgres 15/16 migration, frontend typecheck, backend pytest).

## 0.6.13 — authenticate + correctly shape the AIFactory from-plan handoff (2026-06-10)

- **Fix the trusted-plan handoff so AIFactory takes the skip-planning fast path (#517).** PFactory posted the bare contract to `/api/tasks/from-plan`; AIFactory's `FromPlanRequest` expects the signed contract under a `plan` body field plus `title`/`description` query params → it 422'd and PFactory silently fell back to `create-and-run` (AIFactory re-planned, the Task Contract incl. the TFactory test plan discarded). Now posts `{plan: contract}` with title/description. Paired with the shared `AIFACTORY_TRUSTED_PLAN_KEY_PFACTORY` (now set) and AIFactory making file footprints optional.
## 0.6.12 — Fix issue→plan ingest channel (2026-06-10)

- **Creating a plan from a GitHub issue now actually works.** v0.6.9 ingested
  with `channel: 'github'`, but the plan's `source_channel` is a literal that
  only accepts `portal|cli|mcp|github_issue|github_discussion|agent` — so Create
  Plan returned HTTP 400. Use `github_issue`. Verified end-to-end on the live
  cluster (ingest → board_state backlog → GET by id → present in the board list).

## 0.6.11 — authenticate PFactory→AIFactory handoff (2026-06-10)

- **Fix the PARR handoff 401 (#363).** The live contract emit POSTed to AIFactory's `/api/tasks/from-plan` (and the `create-and-run` fallback) with no `Authorization` header, so AIFactory's auth middleware rejected it (401) and the whole `emit-contract` failed with a 500. The handoff client now attaches `Authorization: Bearer` from the shared in-cluster token (`APP_API_TOKEN`/`PFACTORY_MCP_SECRET`).
## 0.6.10 — "View Plan" opens the plan from a GitHub issue (2026-06-10)

- **"View Plan" on a GitHub issue opens the created plan on the Planning board.**
  Follow-up to 0.6.9: the action navigated to Planning but didn't open the plan.
  `PlanningView` now takes a `focusSessionId` (guarded on it being a loaded plan
  session) and opens that session's detail; the issue-detail action is relabelled
  Task → Plan.

## 0.6.9 — GitHub issue → plan, not coding task (2026-06-10)

- **Creating a task from a GitHub issue now creates a PLAN.** Inherited from the
  AIFactory fork, both issue → task entry points created an AIFactory coding/build
  spec (`POST /api/projects/{id}/tasks`) instead of a planning session. They now
  ingest the issue into the planning pipeline (`POST /api/plan/sessions/ingest-text`)
  so it lands in **Plans ready** on the Planning board (ingest → process → review
  → emit) — matching PFactory's product identity. Affects the single-issue
  investigate flow (`investigation-store.ts`) and the batch-approve flow
  (`useAnalyzePreview.ts`).

## 0.6.8 — bash sandbox toggle for k3d (2026-06-10)

- **Agent bash no longer breaks under the OS sandbox on k3d (AIFactory #363).** Mirrors AIFactory v3.6.9: bwrap can't mount `/proc` on k3d (the node is a container), so the SDK's bash sandbox broke every agent command. Gated `sandbox.enabled` behind `AIFACTORY_BASH_SANDBOX` (default on); set `false` on the cluster — bash works, isolation via the K8s pod boundary + command allowlist until gVisor lands. Also includes the agent-sandbox apt deps (#98) + GHCR_PAT push fix shipped earlier on main.
## 0.6.7 — Restore the animated Planning rail (2026-06-09)

> Bring back the animated ring-medallion pipeline rail on the Planning Board —
> this time correctly driven by plan sessions.

- **Animated PipelineRail restored.** v0.6.5 swapped the task `KanbanBoard`
  (which rendered the rail) for the static `PlanBoard` and lost it. `PlanBoard`
  now renders `PipelineRail` at the top, fed by the same plan sessions the
  columns show (grouped by `board_state`) — ring medallions, count badges,
  animated arcs/halos, and marching-ant connectors are back.

## 0.6.6 — Plans survive restarts (disk persistence) (2026-06-09)

> The PlanService store was in-memory only, so every pod restart/redeploy wiped
> all plans. Add opt-in disk persistence so they survive.

- **Persistent plan sessions.** With `PFACTORY_PLAN_PERSIST=1`, every plan
  mutation is mirrored to `<store_dir>/<id>.json` (atomic temp+rename) and the
  set is reloaded on startup. Store dir defaults under `~/.pfactory` (the
  deployment's PVC), override via `PFACTORY_PLAN_STORE_DIR`. Off by default so
  unit tests stay hermetic; load/save are best-effort (missing dir → empty,
  corrupt file skipped, disk hiccup never breaks a request).

## 0.6.5 — Unified Planning board + trimmed nav (2026-06-09)

> Planning portal fixes: one data source behind List and Board, and a leaner
> left nav.

- **Planning List & Board show the same data.** Board mode now renders the
  plan-session kanban (`PlanBoard`, bucketed by `board_state`) over the same
  global plan-store sessions the List view uses — previously Board showed the
  project-scoped AIFactory *task* board, which sat empty when sessions existed
  but no project/tasks were selected. Selecting a board card opens its detail in
  the List pane.
- **Trimmed left nav.** Removed the **Worktrees** and **Changelog** items from
  the sidebar.

## 0.6.4 — Per-user API tokens + Ollama Cloud provider (2026-06-09)

> Ship the merged #93/#94 work in a deployable image: personal API tokens for
> programmatic access, and Ollama Cloud as a first-class LLM provider.

- **Per-user API tokens on `/api/*` (#93).** `TokenAuthMiddleware` now accepts a
  personal `acw_` token as a `Bearer` on the REST API, gated on a new `api`
  scope so MCP-only keys stay scope-isolated. Expired/revoked keys are rejected
  and `last_used_at` is recorded. The mint UI gains the `api` scope (section
  relabelled "API Tokens"). Lets MCP / `/handover` clients authenticate with an
  attributable, revocable per-user token instead of the shared `APP_API_TOKEN`.
  See `guides/api-tokens.md`.
- **Ollama Cloud provider (#94).** Hosted OpenAI-compatible inference at
  `https://ollama.com`, authed by `OLLAMA_API_KEY`, mirroring the GitHub Models
  wiring — routes through the openai-compatible backend. Models route to it via
  a `:cloud`/`-cloud` suffix (e.g. `glm-5:cloud`) or an explicit `ollama-cloud:`
  prefix (e.g. `ollama-cloud:gpt-oss:120b`). Config via `OLLAMA_CLOUD_BASE_URL`
  (default `https://ollama.com`) + `OLLAMA_API_KEY`. See `guides/ollama-cloud.md`.

## 0.6.0 — Backstage onboarding + observability instrumentation (2026-06-05)

> Make PFactory a first-class citizen of the platform: register it in the
> Backstage software catalog with TechDocs, and start emitting the token
> usage CFactory needs to attribute cost across the Factory family.

- **Completion-event token usage (#60).** PFactory's completion event to
  CFactory `/api/events` now carries the additive RFC-0001 v1.1 `usage` block
  (`input_tokens` · `output_tokens` · `total_tokens` · `cost_usd` · `model`),
  so the cockpit **Tokens & cost** page can attribute spend to PFactory instead
  of showing it as *"not instrumented yet."* A new zeros-safe `PlanUsage`
  accumulator (`plan/usage.py`) sums the Plan run's LLM seams; the block is
  honestly zero on the deterministic path and reports real tokens/cost the
  moment an LLM seam runs. Additive and optional — no schema break.
- **Backstage catalog + TechDocs (#55–#59).** PFactory is onboarded to the
  Backstage software catalog with enriched annotations, a `pfactory-portal`
  component (`subcomponentOf pfactory`), TechDocs (MkDocs) wired with a
  strict-build, CI catalog validation, and the Backstage AI skills installed.
- **Port move (#54).** The portal moves to **3114** (backend) / **3115**
  (frontend) to avoid local collisions across the Factory suite.

## 0.5.0 — Bidirectional AIFactory ↔ PFactory integration (2026-06-03)

> Close the loop with AIFactory: when PFactory's tests find problems, hand a
> **correction** back to AIFactory for a fix, then re-test — bounded so it can't
> run away. The reverse of `/handover-to-pfactory`. Epic
> [#182](https://github.com/olafkfreund/PFactory/issues/182).

- **Hand-back pipeline (#182).** New `agents/handback/` packages a finished
  run's failures into a `QA_FIX_REQUEST.md`-shaped correction and (opt-in) sends
  it to AIFactory's QA Fixer:
  - **Traceability (#183).** The snapshotter records the AIFactory hand-back
    target (`aifactory{project_id,spec_id,api_url,task_id}` + `correction_cycle`)
    in `context/source.json`; `api_url` defaults to AIFactory's web-server
    (`http://localhost:3101`, override `PFACTORY_AIFACTORY_API_URL`).
  - **Builder + renderer (#184).** `request.py` + `render.py` — pure-compute
    selection of failing tests → a deterministic fix-request payload (reuses the
    triage report + the visual correction plan).
  - **Sender + Triager hook (#185).** `send.py` writes
    `findings/handback_request.{md,json}` always and POSTs only on
    `dry_run=False AND confirm`; the Triager's terminal-status hook *prepares*
    (default ON) and *sends* on opt-in (`PFACTORY_HANDBACK_SEND=1`), mirroring
    `PFACTORY_TRIAGER_GIT_WRITE`.
  - **Operator skill + CLI (#186).** `/handback-to-aifactory` (+ AIFactory
    companion) previews then sends via the AIFactory MCP tool
    `task_apply_correction`, or `python -m agents.handback <spec_dir> --send`.
  - **Bounded closed loop (#187).** `loop.py` + `/pfactory-fixloop` drive a
    test→fix→re-test cycle that stops at **passed**, or **stuck** (cap
    `PFACTORY_HANDBACK_MAX_CYCLES` default 2, or no progress).
  - **AIFactory receiver** (sister repo, `AIFactory#317`): `POST
    /api/tasks/{task_id}/apply-correction` + MCP `task_apply_correction` write
    `QA_FIX_REQUEST.md` onto the original spec and run the existing QA Fixer.
  - Dry-run-first + opt-in throughout (no automatic pushes). See
    `guides/aifactory-handback.md` and
    `docs/plans/2026-06-03-aifactory-pfactory-handback-design.md`.

## 0.4.0 — Visual Inspection Run + SaaS connector targets (2026-06-03)

> A new **Visual Inspection Run** feature (all no-tenant phases shipped) plus the
> first-class **SaaS connector** target. Epic
> [#170](https://github.com/olafkfreund/PFactory/issues/170).

- **Visual Inspection Run (#170).** Record a generated Playwright **browser** run
  (trace + video + step-labeled verification *and* error screenshots) and package
  it into `automated-test/<YYYY-MM-DD-HHMMSS>/` with a deterministic human report,
  an LLM correction plan (injectable seam + deterministic fallback), a GitHub
  issue export (dry-run), and `meta.json`. New `agents/visual_inspection/`
  (`packager` · `report` · `correction_plan` · `issues` · `store`); a
  `write_paths_to_branch` git helper to commit the folder to the SUT repo
  (dry-run default); a portal **Visual Reports** page + `/api/visual-inspections`
  routes; and a `/handover-to-pfactory` opt-in (`visual_inspection {enabled,
  target, flow}` threaded through `task_create_and_run`). Phases P1/P2/P4/P5
  shipped; **P3** (ServiceNow browser/SSO) remains, needing a live tenant.
  See `docs/plans/2026-06-03-visual-inspection-run-design.md`.
- **SaaS connector target (#111).** A first-class `type: connector` target
  (ServiceNow / Salesforce / SAP / MuleSoft) reusing the http + credential-vault
  auth, plus a platform registry mapping each platform → API style · `library/`
  check template · guidance. See `guides/saas-connectors.md`.
- **storageState login-once scaffolding (#107).** Gen-Functional scaffolds
  `auth.setup.ts` + a `requires_auth` Playwright config from a ref-auth target's
  selectors, so a browser test logs in once and reuses the session.

## 0.3.0 — Cloud testing (AWS/GCP/Azure), platform foundations + portal redesign (2026-06-03)

> The cloud epic ships end-to-end across three providers, four backlog
> capabilities get their foundations wired + tested, and the portal gets a
> flagship-grade design pass. Headlines below; the credential-broker fast-follow
> work is folded in from the prior Unreleased section.

- **Cloud infrastructure testing — AWS · GCP · Azure (epic #133, complete).**
  A read-only assessment flow: access gate → discovery (host `aws`/`gcloud`/`az`)
  → Mermaid topology → Prowler/CIS scan (OCSF) in `pfactory-runner-cloud` →
  accept/flag/reject verdict → downloadable remediation plan. GCP uses ADC,
  Azure uses `--az-cli-auth` (the image bundles `azure-cli`); all three
  live-verified read-only against real accounts. `frameworks/cloud-discover` +
  `frameworks/cloud-prowler` descriptors + a high-signal check library (#138).
  Launch from the portal — **+Task → Cloud Infrastructure** runs the discovery
  gate first, then backgrounds the assessment; reports land in **Cloud Reports**.
  See `guides/cloud-testing.md`.
- **Test-target login credentials wired into the lanes (#107).** A
  `auth: {type: ref}` target's credential is resolved and injected
  (`TEST_USERNAME`/`TEST_PASSWORD`) into the api/browser run, egress-gated and
  wiped after — so a generated test can log in to a SUT, then test it.
- **Kubernetes port-forward dispatch wired into the Evaluator (#108).** A
  `type: kubernetes`, `port_forward: true` target is `kubectl port-forward`-ed
  for the run lifetime (auth via the read-only kubeconfig), its
  `http://localhost:<port>` injected as `PFACTORY_TARGET_URL`, torn down on
  success and failure.
- **Visual-regression baselines surfaced in the portal (#109).** A portal API
  over `agents.evidence.visual_baseline` — list / serve / accept (traversal-
  guarded) — backing the Playwright `toHaveScreenshot` template + the
  threshold/anti-flake guidance already shipped.
- **Portal redesign.** Flagship-grade pass: home Tests list + Cloud Reports as
  card layouts with humanised time and verdict-driven status colour; a branded,
  atmospheric login; a grouped top-bar status cluster; the new Gruvbox flask
  favicon; and a fix for the New Task dialog's leftover Ocean-theme colours.

- **Fix: Evaluator no longer fails on a verdicts.json with trailing data.** The
  LLM sometimes wraps the JSON in a ```` ```json ```` fence or appends a
  sentence after it, which made strict `json.loads` raise *"Extra data"* and
  the task land in `evaluator_failed` / `evaluator_invalid_verdicts`. The
  validator now parses leniently (fence-strip + `raw_decode` of the first JSON
  value) and rewrites the salvaged object so the Triager reads clean JSON.

- **Workload-identity federation (#74).** Mint short-lived scoped credentials
  from an OIDC token via a `wif` block in `~/.pfactory/credentials.json`. AWS
  STS `AssumeRoleWithWebIdentity` is implemented (`pfactory_secrets/wif.py`);
  `resolve_cloud("aws")` returns short-lived keys that the broker caches with
  their TTL and re-mints near expiry. GCP WIF / Azure federated tokens routed
  (fast-follow). Completes the Credential Broker epic (#62).
- **Sandbox credential injection (#73).** Network-enabled lanes (api /
  integration) can authenticate inside the Docker sandbox — broker-resolved
  cloud tokens as env vars plus a kubeconfig bind-mounted read-only — gated by
  `network != none` **and** egress opt-in. The unit lane (`--network=none`)
  gets nothing; mounted secret files are wiped after the run. Seam:
  `tools/runners/sandbox_credentials.py` + `DockerRunner.run(secret_files=…)`.
- **Operator credential config (#71).** Formalised the
  `~/.pfactory/credentials.json` (0600) schema/loader
  (`pfactory_secrets/operator_config.py`): a `cloud` block (provider → backend
  ref) plus a `credentials` block of named sets, the host-wide analogue of the
  per-project `.pfactory.yml` `credentials:` (project wins on collision).
- **Triager completion callback (#85).** When a task reaches a terminal
  status, the Triager can notify a watcher so `/pfactory-watch` needs no
  polling. Two opt-in, best-effort channels (both OFF by default; a failing
  target never breaks the pipeline): `PFACTORY_COMPLETION_WEBHOOK=<url>`
  (POSTs `{task_id, project_id, status, phase, updated_at}`) and
  `PFACTORY_COMPLETION_SENTINEL=1` (writes `findings/COMPLETED.json`).

## Unreleased — Credential Broker (epic #62)

> Agents can now authenticate to cloud environments using vault-backed or
> locally-encrypted credentials, gated by an honest egress posture. See
> `guides/credentials.md` and `docs/plans/2026-05-30-credential-broker-design.md`.
>
> **Pluggable secrets backends** (`apps/backend/pfactory_secrets/`). A
> `SecretsBackend` abstraction + factory (mirrors `providers/factory.py`) +
> ref routing (`env:` · `sops:`/`age:`/`agenix:` · `vault:` · `azurekv://` ·
> `aws-sm://` · `gcp-sm://`). Cloud SDKs import lazily — an absent package makes
> only that backend unavailable. (#63 #64 #66 #67 #68 #69)
>
> **CredentialBroker** (#65) extends the existing `core/mcp_credentials.py`
> chain with a vault-fetch head, materialises file creds (kubeconfig, GCP ADC)
> at **0600** in a per-task scratch dir, **wipes** them on task end, and wires
> resolved env into the agent via `core/client.py` (off unless egress is on).
>
> **Honest egress** (#8): `.pfactory.yml` `egress.enabled` gate (default OFF) +
> `credentials:` block; a secret-free egress **manifest** + badge; log redaction;
> `python -m pfactory_secrets.cli audit|doctor|resolve`.
>
> Fast-follows: sandbox-test injection (#73), OIDC/workload-identity
> federation (#74). ~99 new tests across the secrets suite.

## 0.2.2 — Multi-provider hardening: Codex auth + GitHub Copilot CLI (2026-05-30)

> Makes the non-Claude provider lanes reliable for demos and BYO-LLM.
>
> **Codex now works regardless of your global `codex login`.** A bare
> ChatGPT-account login rejects every model ("model is not supported when
> using Codex with a ChatGPT account"), which silently broke PFactory's Codex
> lane. `codex_agentic.py` now provisions a PFactory-owned `CODEX_HOME`
> (`~/.pfactory/codex-home/`) with an api-key `auth.json` built from
> `OPENAI_API_KEY` and points the `codex mcp-server` subprocess at it — your
> global login is left untouched. It also surfaces MCP run errors instead of
> swallowing them as "(no output from Codex MCP)", resolves the `codex` shell
> alias to `codex-cli`, and defaults to `gpt-5.3-codex`. Verified end-to-end:
> Planner emits a valid plan even with the broken ChatGPT login still active.
>
> **New provider: GitHub Copilot CLI** (`copilot:<model>`). A first-class
> agentic provider (`copilot_agentic.py`) that runs `copilot -p "<prompt>"
> --allow-all-tools --model <model>` headlessly — Copilot runs its own tool
> loop in one shot. Models: `claude-sonnet-4.5` (default), `claude-sonnet-4`,
> `gpt-5`, billed to your Copilot subscription. Routed via the factory
> (`copilot:gpt-5` correctly resolves to Copilot, not Codex). Verified
> end-to-end: Planner produced a 7-subtask plan on `copilot:claude-sonnet-4.5`.
>
> **Ollama / local models can now write the workspace.** Ollama is the only
> provider whose file ops run through PFactory's own `ToolExecutor`, which was
> sandboxed to a single root (the SUT project dir). The Planner/Gen-Functional/
> Evaluator write into the spec/workspace dir — *outside* that root — so every
> `Write` was denied and the model burned all its turns retrying (looked like a
> convergence failure; it wasn't). `ToolExecutor` now takes `extra_roots`, and
> the spec dir is threaded in for the Ollama provider. Verified:
> `qwen2.5-coder:14b` Planner went from 25-turn timeout to **PASS (3 subtasks)
> in ~36s**.

## 0.2.1 — Version honesty + docs reconciliation (2026-05-30)

> Housekeeping release. No runtime behaviour change.
>
> **Version stamp corrected.** `package.json`, `apps/frontend-web/package.json`,
> and `apps/backend/__init__.py` were still on the inherited AIFactory `3.0.2`
> despite the product being on the v0.x line. Now `0.2.1` — the honest next
> patch after the v0.2.0 release. (Heading uses the bare `## 0.2.1` form that
> `release.yml` validates, unlike the older `## vX.Y.Z` entries below.)
>
> **Docs reconciled to the v0.2 lane spine.** README + CLAUDE.md no longer
> describe the retired v0.1 `Functional / SAST / DAST / Fuzz` lanes; security
> scanning is stated as out of scope (delegated to dedicated pipelines). See
> issues #34 / #35 under epic #33 (Product Hardening & Market Fit).

## v0.2.0 — Enterprise Test Framework Spine (2026-05-29)

> All 16 v0.2 tasks shipped + the deferred Task 16 follow-up (Triager
> evidence-links). Tagged + released:
> <https://github.com/olafkfreund/PFactory/releases/tag/v0.2.0>.
>
> **Backend tests: 1177 passing** (was 531 at v0.1.0-mvp — **+646**).
> **Frontend tests: 49 (LaneStatusGrid) + 187 (PFactoryTaskDetail with
> evidence tab) + the wider suite.**
>
> **Task 16 follow-up (deferred commit 4) landed:** Triager now surfaces
> portal evidence links per accepted/flagged candidate in
> `triage_report.md`, so PR reviewers can click straight from the comment
> to screenshots / video / trace.zip / network.har. Threaded via a new
> optional `spec_dir` param on `build_report`; v0.1 callers
> (`build_report` without `spec_dir`) stay backward-compatible with
> `evidence_urls_by_test_id={}`. Ordering is fixed (screenshots → video →
> trace → network → others by sorted key) so the report stays
> byte-identical for the same input. 7 new tests in
> `tests/test_triage_report.py` covering: empty-evidence v0.1 path,
> spec_dir walk wiring URLs into the report, markdown emoji bullets
> rendered, no-evidence-dir omitted, flagged-yes/rejected-no scope,
> deterministic ordering, ghost-test_id pruned.
>
> **Backend tests: ~1175 passing · Frontend tests: 49 (LaneStatusGrid)
> + 187 (PFactoryTaskDetail with evidence tab) + suite.**

### All 16 tasks closed

| Task | Issue | What shipped |
|------|-------|--------------|
| Task 0  | #16 | Lane spine rename (FUNCTIONAL→UNIT etc.) + frontend reskin |
| Task 1  | #17 | Framework descriptor registry (3 frameworks at MVP, ramp path to 80) |
| Task 2  | #18 | `.pfactory.yml` schema + parser + validator (Pydantic v2) |
| Task 3  | #19 | `.pfactory/tests-catalog.json` schema + atomic IO + 3-step lookup + migration primitive |
| Task 4  | #20 | Snapshotter extension (reads `.pfactory.yml` + tests-catalog into `context/`) |
| Task 5  | #21 | Planner polyglot subtask schema `(language, framework, target_name, intent)` |
| Task 6  | #22 | Gen-Functional generic prompt + per-framework `FrameworkDescriptor.context_block` injection |
| Task 7  | #23 | Per-framework Docker runner images (pytest / Jest / Playwright) + CI workflow |
| Task 8  | #24 | Browser-lane AppRuntime (docker-compose + HTTP HEAD health-poll) |
| Task 9  | #25 | Evaluator per-language primitives — TypeScript `preflight.py` (tsc) / `flake_lint.py` (ESLint) / `mutate_probe.py` (Stryker) |
| Task 10 | #26 | Evaluator coverage adapter (null vs zero for Browser lane per Decision 11) |
| Task 11 | #27 | Triager update-in-place vs create-new vs skip-locked via tests-catalog (3-step lookup) |
| Task 12 | #28 | 15 starter templates (5 each for Playwright / Jest / pytest) + `string.Template` engine |
| Task 13 | #29 | Skills + slash commands — `pfactory-init` / `pfactory-add-test` / `pfactory-from-template` + handover update |
| Task 14 | #30 | Portal endpoints — frameworks / templates / skills / catalog (FastAPI shim pattern) |
| Task 15 | #31 | LaneStatusGrid full reskin (5 independent lanes) + `pfactory init` / `pfactory migrate v0_1_catalog` CLIs |
| Task 16 | #32 | Test evidence capture (screenshots / video / trace / HAR) + retention enforcer + portal endpoint + frontend Evidence tab |

### Task 16 highlights

- **Test evidence capture** — every Browser-lane failure produces
  screenshots + video + trace.zip; every API/Integration test produces a
  network.har. Evidence stored at
  `spec_dir/findings/evidence/<test_id>/`, served via the portal, and
  rendered in a new **Evidence** tab in `PFactoryTaskDetail`.
- **Evidence retention enforcer** — prunes artefacts per configurable
  policy (failures: forever; flagged: 90 days; passing: 7 days; size cap
  per task). Fully injectable `now` parameter for deterministic tests.
- **CatalogEntry evidence fields** — `last_evidence_run_id` and
  `evidence_urls` (via `evidence_urls_raw` + `.evidence_urls` property)
  added to the test catalog; backward-compatible with pre-Task-16 catalogs.
- **EvidencePolicy** in `.pfactory.yml` — concrete typed sub-models for
  `browser:`, `api:`, and `retention:` blocks replace the freeform
  placeholder.
- **Portal evidence endpoint** —
  `GET /api/pfactory/tasks/{spec_id}/evidence/{test_id}/{artifact}` with
  content-type by extension and path-traversal rejection on all three
  path segments.
- **90 new backend tests** across 4 test modules; **8+ new frontend tests**
  in `PFactoryTaskDetail.test.tsx`.

---

## v0.2 — Enterprise Test Framework Spine (in progress)

> Successor to [v0.1.0-mvp](#v010-mvp--walking-skeleton-2026-05-28).
> v0.2 lights the **Browser** lane (Playwright via a docker-compose
> AppRuntime), adds the **API** + **Integration** lanes (HTTP/contract +
> testcontainers), and ships the **framework descriptor registry**,
> **`.pfactory.yml`** target schema, and **`.pfactory/tests-catalog.json`**
> cross-run continuity store. Planner becomes polyglot per-subtask
> (Python+TypeScript at MVP); Gen-Functional generalises via per-framework
> templates + context blocks; Evaluator gains TypeScript primitives
> (tsc / ESLint / Stryker); Triager learns update-in-place vs create-new
> via the catalog; evidence (screenshots / video / trace / HAR) is
> auto-captured and served by the portal for human review.
>
> Driver: `docs/plans/2026-05-28-enterprise-test-frameworks-design.md`
> (11 locked decisions, 80 frameworks catalogued).
> Task plan: `docs/plans/2026-05-28-enterprise-test-frameworks-tasks.md`
> (16 tasks, ~95 commits, ~975 tests at the v0.2 finish line).

### ⚠ BREAKING CHANGE — Lane spine rename (Task 0 / #16)

The `Lane` enum's vocabulary swapped from v0.1's pipeline-stage terms to
v0.2's **modality-based** decomposition (Decision 2):

```
v0.1                       →   v0.2
─────────────────────────────────────────
Lane.FUNCTIONAL            →   Lane.UNIT
Lane.SAST   (out of scope) →   Lane.BROWSER     (new — Playwright)
Lane.DAST   (out of scope) →   Lane.API         (new — HTTP/contract)
Lane.FUZZ   (out of scope) →   Lane.INTEGRATION (new — testcontainers)
Lane.MUTATION              →   Lane.MUTATION    (unchanged)
```

Why: the v0.1 lane names tracked the *security-pipeline* metaphor we
adopted from AIFactory. v0.2's brief (per the user's direction during
the `/super-brainstorm` interview that produced the design doc)
narrowed the product to **functional + feature testing** — security
scanning is owned by separate pipelines / controllers. The new lane
names describe the *modality* of the test (where it runs, what it
exercises), not the pipeline stage.

**Compatibility through v0.2 (removed in v0.3):**

- `Subtask.from_dict({"lane": "functional", ...})` still parses; the
  string is remapped to `Lane.UNIT` with a `DeprecationWarning`.
- `Subtask.from_dict({"lane": "sast", ...})` (and `"dast"`, `"fuzz"`)
  likewise remaps to `Lane.UNIT` with a warning.
- `lane_dispatch.dispatch_lane(lane="functional", ...)` lights the lane
  via the same DockerRunner path used by `"unit"`, also with a warning.
- `lang_registry.get_tool_for_lane(lang, "functional")` returns `None`
  (the registry is keyed on the new lane vocabulary; remap upstream).
- Workspaces created against v0.1 (`status.json["lane_progress"]`
  keyed on `"functional"`) remain readable — the MCP `task_status`
  surface returns the new `"unit"` key but old files lift correctly.

**Frontend:** `LaneStatusGrid` reskinned in lockstep — the lit lane
(was the FUNCTIONAL card showing the current task's status) is now
the **Unit** card; the four placeholder cards relabel to **Browser**
(Phase 2), **API** (Phase 3), **Integration** (Phase 4), **Mutation**
(Phase 5). The component's prop renamed: `functionalStatus` →
`unitStatus`. Full visual polish (icons + colors per lane) lands in
Task 15 (#31).

### Tasks shipped in v0.2

- **#16 Task 0**: Lane rename + breaking-change migration
- **#22 Task 6**: Gen-Functional refactor — generic prompt + context injection

  Gen-Functional is now polyglot. The v0.1 Python+pytest-specific prompt is
  preserved as `prompts/gen_functional-v01-legacy.md` (removed in v0.3). A
  new generic `prompts/gen_functional.md` is parameterized at runtime by the
  framework descriptor's `context_block`. The prompt helper
  (`get_pfactory_gen_functional_prompt`) accepts an optional
  `framework_descriptor` argument (pass `None` for the legacy path; a
  `DeprecationWarning` is emitted). The dispatcher (`gen_functional.py`)
  calls `framework_registry.load_registry()` per subtask, resolves the
  descriptor, and injects it into the prompt assembly. The runner image
  (`DockerRunner(image=...)`) is similarly parameterized by
  `descriptor.runtime.image` instead of the hardcoded
  `pfactory-runner-python:latest`. 25 new tests (57 total across the two
  gen_functional test files).

- **#30 Task 14**: Portal endpoints — framework registry, templates, skills, catalog

  Five new read-only FastAPI routes under `/api/pfactory/`:

  - `GET /api/pfactory/frameworks` — list all registered frameworks (name,
    language, lanes, coverage_strategy, version_range, template_count),
    sorted alphabetically.
  - `GET /api/pfactory/frameworks/{name}` — full `FrameworkDescriptor` as
    JSON. 404 for unknown names; 400 for path-traversal.
  - `GET /api/pfactory/templates?framework={name}` — list templates for a
    framework (name + metadata). 400 if param absent; 404 if framework
    unknown.
  - `GET /api/pfactory/templates/{framework}/{name}` — full template body +
    metadata. 404 if framework or template unknown; 400 for path-traversal
    on either segment.
  - `GET /api/pfactory/skills` — list `.claude/skills/*/SKILL.md` bundles
    with parsed YAML frontmatter. Gracefully returns `{"skills": []}` when
    the directory is absent (Task 13 may not yet be merged).
  - `GET /api/pfactory/tasks/{spec_id}/catalog` — serve the spec's
    `context/tests_catalog.json` snapshot verbatim. 404 if not snapshotted.

  All routes follow the FastAPI-shim-friendly pattern from v0.1's
  `pfactory_tasks.py` (no hard fastapi import; route functions are unit-
  testable without fastapi installed). 127 new tests across four test
  files (`test_pfactory_routes_frameworks.py` · `test_pfactory_routes_
  templates.py` · `test_pfactory_routes_skills.py` + 5 new /catalog
  cases in `test_pfactory_routes_tasks.py`).

- **#31 Task 15**: LaneStatusGrid full reskin + `pfactory init` + `pfactory migrate` CLIs

  LaneStatusGrid receives a complete reskin: all five lane cards (Unit /
  Browser / API / Integration / Mutation) are independently lit by
  `laneStatuses: Partial<Record<LaneId, string|null>>`. Each lane has a
  unique icon (CheckSquare / Globe / Plug / Network / Zap) and accent
  colour (blue / purple / green / orange / red). `PFactoryTaskDetail`
  derives per-lane statuses from `status_json.lane_progress` with v0.1
  compat fallback. `unitLaneState` kept as alias.

  Two new backend CLI commands:
  - `python -m cli init` — interactive scaffolder for `.pfactory.yml` +
    empty `.pfactory/tests-catalog.json`. Non-interactive mode testable
    via flags. Validates output via `load_pfactory_yml()`.
  - `python -m cli migrate v0_1_catalog` — walks
    `~/.pfactory/workspaces/*/specs/*/` and consolidates per-spec test
    entries into per-repo `.pfactory/tests-catalog.json` via the
    existing `tests_catalog.migration.migrate_v0_1_workspace` primitive.
    Dry-run flag prints the plan without writing.

  21 new backend tests (`test_cli_init.py` + `test_cli_migrate.py`);
  23 new frontend LaneStatusGrid tests (49 total in the file).

---

## v0.1.0-mvp — Walking Skeleton (2026-05-28)

> First tagged release. The MVP walking-skeleton pipeline is complete:
> a Claude Code session in an AIFactory repo can invoke
> `/handover-to-pfactory` and the four-agent pipeline (Planner →
> Gen-Functional → Evaluator → Triager) produces a pytest test suite +
> verdicts + a triage report against the AIFactory feature branch.
>
> Functional lane (Python) is active; SAST / DAST / Fuzz / Mutation
> lanes are Phase 2-5 placeholders in the portal.
>
> Tests: **531 backend + 112 frontend = 643 total**, plus a 9-scenario
> manual end-to-end smoke runner (`scripts/e2e-smoke.sh`). Side-effects
> (git commit + PR comment) default to dry-run per the
> "no automatic pushes" policy.

### Tasks shipped (all 12)

  - **#2  Task 1**: Hard fork from AIFactory + scaffold
  - **#3  Task 2**: MCP server + `/handover-to-pfactory` skill
  - **#4  Task 3**: Workspace + snapshotter
  - **#5  Task 4**: Docker runner + lane dispatcher + lang registry
  - **#6  Task 5**: Planner agent (initial + replan + stuck-at-2 transition)
  - **#7  Task 6**: Gen-Functional agent (pre-flight static check +
                    flake-risk lint guardrails)
  - **#8  Task 7**: Evaluator (5-signal verdict pipeline:
                    coverage delta · 3× stability · mutate-and-check ·
                    flake-lint promotion · LLM semantic relevance)
  - **#9  Task 8**: Triager (dedup + rank + report + git_writer +
                    pr_comment, all dry-run by default)
  - **#10 Task 9**: Portal backend retheme (FastAPI `/api/pfactory/tasks`
                    + 5 artefact endpoints + WebSocket log stream)
  - **#11 Task 10**: Portal frontend retheme (React lane status grid,
                    task list, detail view, log viewer, shell)
  - **#12 Task 11**: End-to-end smoke (9 verification scenarios + bash
                    orchestrator + structural test harness +
                    operator guide)
  - **#13 Task 12**: Documentation + tag v0.1.0-mvp (this release)

### Pipeline architecture

```
  Planner ─► Gen-Functional ─► Executor ─► Evaluator ─► Triager
   (#6)        (#7)              (#5)        (#8)        (#9)
```

Each agent's success path schedules the next via env-gated async tasks
(`PFACTORY_AUTO_PLAN`/`GENERATE`/`EVALUATE`/`TRIAGE`, all default ON).
Gen-Functional → Planner replan loops when a guardrail rejects, capped
by `replan_count >= 2` → `status=stuck`.

### Test surface

  | Suite | Cases | Run cmd |
  |---|---:|---|
  | Backend non-SDK | 531 | `pytest -q tests/` |
  | Frontend (vitest + RTL) | 112 | `cd apps/frontend-web && vitest run` |
  | E2e smoke (manual) | 9 scenarios | `scripts/e2e-smoke.sh --all` |

Every Claude SDK + Docker call is mocked at a seam so CI runs in seconds
without API keys or daemons. The e2e smoke exercises the real stack and
is operator-driven.

### Workspace layout

Per-task state lives at `~/.pfactory/workspaces/<proj>/specs/<spec>/`:

  - `status.json` — live status / phase / counts
  - `test_plan.json` — Planner's lane-tagged subtasks
  - `context/` — frozen AIFactory spec + diff + replan_request.json
  - `tests/` — Gen-Functional's generated pytest files
  - `findings/` — verdicts.json + triage_report.{md,json} + mutants/
  - `logs/` — per-agent transcripts

### Triager dry-run defaults

Per CLAUDE.md "no automatic pushes" policy, the Triager's git_writer
and pr_comment helpers default to dry-run (record the argvs they
WOULD invoke without executing). Operators opt in via env:

  - `PFACTORY_TRIAGER_GIT_WRITE=1` — actually commit accepted tests
  - `PFACTORY_TRIAGER_PR_COMMENT=1` — actually `gh pr comment`

### Deferred for v0.1.1+ (see #14)

  - **AIFactory `runners/github/` trim** (sub-task 8.4): ~21,600 LOC
    inherited PR-review machinery. Web-server still consumes parts;
    needs careful surgery.
  - **AIFactory spec-creation routes trim** (sub-task 9.2): inherited
    FastAPI endpoints we don't use.
  - **Inherited React spec wizard UI trim** (sub-task 10.2): 355
    TS/TSX files; PFactory components live alongside cleanly.
  - **Live log streaming**: WS sends ONE snapshot on connect at MVP;
    live tail-as-file-grows is Phase 2.
  - **Per-test coverage XML wiring**: `coverage_delta` primitive is
    fully tested but inputs aren't wired yet — degrades to
    "not computed".
  - **`source.json` PR + repo_slug fields**: snapshotter doesn't
    populate yet — operator sets them manually for now.

### Known sharp edges

See `guides/e2e-smoke.md` "Phase-2 backlog" for the full catalogue.
Highlights:

  - Verification field schema drift (`planner.md` emits `"command"`;
    dataclass has `run`). Both shapes accepted via duck-typing.
  - Manual smokes 6/8/9 lack auto-assertions (intentional —
    require docker/gh state changes).
  - NixOS devShell sets `NODE_ENV=production`; must `unset NODE_ENV`
    before `npm install` in `apps/frontend-web/`.

### Documentation

  - `README.md` — front door + quickstart
  - `CLAUDE.md` — guidance for Claude Code sessions inside this repo
  - `guides/e2e-smoke.md` — 9-scenario operator walkthrough
  - `guides/handover-to-pfactory-skill.md` — companion-skill reference
  - `guides/HANDOVER_WORKFLOW.md` — operator handover flow
  - `guides/CLAUDE_CODE_MCP_TOOLS.md` — MCP tool reference

---

## Unreleased

### ⚖️ Licensing

- **Relicensed from AGPL-3.0 → dual MIT OR GPL-3.0.** PFactory is now
  available under the recipient's choice of either license. See
  `LICENSE`, `LICENSE-MIT`, and `LICENSE-GPL`. SPDX identifier:
  `MIT OR GPL-3.0-only`. The `dataseek.team` enterprise-licensing
  contact line (which referenced a non-existent email) was removed.

### 🏷️ Branding

- **Rebrand `dataseeek` → `olafkfreund`.** The `dataseeek` GitHub org
  doesn't exist; every reference in non-archive files was rewritten to
  point at the actual repo location (`olafkfreund/PFactory`) and the
  actual GitHub Pages URL (`olafkfreund.github.io/PFactory`). Affects
  README badges, docusaurus config, package.json URLs, demo repo path,
  cosign verify identity in image-mirroring drills, and ghcr.io image
  paths in the Helm chart docs.

### 📚 Documentation

- **Full docs rewrite + GitHub Pages site.** The `guides/` directory was
  archived to `docs-archive/2026-05-26/guides/` (git history preserved).
  A fresh Docusaurus site at `docs/` is published to
  <https://olafkfreund.github.io/PFactory/> via a new
  `.github/workflows/docs.yml` workflow. Includes 18 reorganized pages:
  Getting Started, Demo, Concepts (3), Architecture (3 with Mermaid
  diagrams), Wiki (FAQ/Troubleshooting/Glossary), Showcase, Compliance
  (SOC2/GDPR), Contributing, Roadmap. The legacy `guides/` content is
  unchanged in archive form and still searchable via `git log --follow`.

- **README.md slimmed from 557 to 115 lines.** Hero + tagline + 60-second
  quickstart + demo callout + screenshot grid + prominent docs links.
  Everything operational moved to the docs site.

### ✨ Added

- **`scripts/demo.sh`** — end-to-end demo runner (Bash + jq + gh).
  Seeds `olafkfreund/pfactory-demo` with 3 issues, registers the repo
  with your portal, imports the issues as backlog tasks, prompts you
  to drive Claude Code from the terminal, then kicks off an autonomous
  build. Flags: `--yolo`, `--no-reset`, `--portal=URL`.

- **`scripts/capture-screenshots.ts`** — Playwright headless Chromium
  driver that captures 14 named PNGs of the marquee portal views to
  `docs/static/img/screenshots/`. Reproducible — anyone can refresh
  the gallery with `npm -w apps/frontend-web run capture-screenshots`.

- **`Justfile`** — canonical command index. `just --list` shows
  `install`, `backend`, `frontend`, `docs-dev`, `demo`, `screenshots`,
  `test-backend`, `test-frontend`, `test-postgres`, `test-all`.

- **Root `package.json` scripts**: `docs:install`, `docs:dev`,
  `docs:build`, `demo`, `screenshots`.

---

## 3.0.2 - 2026-05-26

Patch release fixing two leftover wiring + branding bugs from v3.0.0.

### 🛠️ Fixed

- **P6 observability never wired into `main.py`**. The
  `server/observability/` package shipped in v3.0.0 (Epic #26 P6)
  but `main.create_app()` never called `install_metrics(app)`,
  `configure_structlog()`, or `app.add_middleware(CorrelationIdMiddleware)`.
  As a result the production portal exposed neither `/metrics` nor
  structured JSON logs nor correlation IDs — despite all P6 unit
  tests passing (they built their own minimal FastAPI app and called
  the functions directly, bypassing main.py). v3.0.2 wires the three
  calls in the correct order:
  - `configure_structlog()` at the top of `create_app()` so
    boot-time logs are already JSON.
  - `CorrelationIdMiddleware` added LAST so it's the outermost
    layer (sets X-Request-ID before TokenAuth runs; 401 responses
    still carry the ID — auditors rely on this).
  - `install_metrics(app)` after all routers are mounted so the
    Prometheus instrumentator can derive cardinality-capped
    `handler` labels from the route table.

  Regression test added at `tests/obs/test_p6_main_wiring.py`:
  imports `main.create_app()` and asserts `/metrics` returns 200 +
  CorrelationIdMiddleware echoes back `X-Request-ID` + the FastAPI
  app title is PFactory + `app.version` matches the package version.
  Gates every PR forward.

- **Leftover Magestic branding in `main.py`**. The v3.0.0 rebrand
  missed three string constants:
  - `title="Magestic AI Web API"` → `"PFactory Web API"`
  - `description="Web API for Magestic AI autonomous coding framework"`
    → `"Web API for PFactory — self-hosted AI task management +
    agent orchestration"`
  - Root-route message `"Magestic AI Web Server"` →
    `"PFactory Web Server"`

  Plus the hardcoded `version="1.0.0"` on the FastAPI app + on
  `/api/health` was a drift hazard. v3.0.2 reads the canonical
  version from `apps/backend/__init__.py` at startup (the file
  `bump-version.js` already updates on every release), via a tiny
  `_read_app_version()` helper. No more silent version-skew.

### Upgrade notes

- Backwards-compatible patch: `helm upgrade pfactory --version 3.0.2`
  picks up both fixes with no schema or config changes.
- Operators who deployed v3.0.1 had a non-functional `/metrics`
  endpoint. After upgrading, configure your Prometheus scrape job
  against the now-live endpoint (see `docs-archive/2026-05-26/guides/operations/observability.md`).

## 3.0.1 - 2026-05-26

Patch release with two operator-visible fixes.

### 🛠️ Fixed

- **SQLite migration crash on fresh install**. The P2.3
  `encrypt_credentials` migration (`c6e3b2d4a8f0`) used a direct
  `op.alter_column(nullable=False)` to re-apply the NOT NULL
  constraint on `email_accounts.access_token` after the encrypted-
  column swap. SQLite doesn't support `ALTER TABLE ... ALTER
  COLUMN ... SET NOT NULL` — backends booting against a fresh
  SQLite (`autoApply=true` in the Helm chart's POC path; default
  local-dev path) crashed during `alembic upgrade head`. Wrapped
  the step in `op.batch_alter_table`, mirroring P3.3's
  `d8f1a3c5e7b9` migration. Postgres deployments are unaffected
  (their behavior was correct via the same native ALTER).
  Regression test added at `tests/secrets/test_p2_sqlite_migration.py`
  that runs `alembic upgrade head` against a temp SQLite file —
  gates every PR going forward.

- **PFactory logo not displaying in the sidebar/loading screen/
  onboarding**. The new logo + favicon assets were stashed before
  P1 work began and never restored to the main release. Bundle
  contains the updated `logo.png` (547 KB, full-res PFactory
  brand), `favicon.ico` (15 KB), `apple-touch-icon.png` (43 KB),
  and 16/32 px favicon variants. The sidebar `<img src="/logo.png">`
  reference is unchanged — the new files just slot in.

### Upgrade notes

- **Operators on v3.0.0**: this is a backwards-compatible patch.
  `helm upgrade` to v3.0.1 picks up both fixes.
- **Operators who already migrated** (the SQLite migration crash
  blocked them from getting that far on v3.0.0): no special
  handling needed — fresh install + `helm install pfactory --version 3.0.1`
  works end-to-end.

## 3.0.0 - 2026-05-26

The PFactory **enterprise GA** release (Epic #26). Self-hosted Helm
chart with PSS-restricted defaults, encrypted-at-rest secrets backed
by 5 KMS backends, OIDC SSO, tamper-evident audit chain, GDPR
right-to-erasure, structured-JSON observability + Prometheus
metrics, and a full SOC 2 / GDPR / STRIDE evidence pack with three
ship-readiness drill scripts.

### ⚠ Breaking changes

- **Forward-only schema migration** `c6e3b2d4a8f0_encrypt_credentials`:
  `email_accounts.access_token`, `email_accounts.refresh_token`, and
  `llm_endpoints.api_key` columns convert from plaintext `Text` to
  encrypted `LargeBinary`. The migration is **forward-only** — there
  is no downgrade path. Operators MUST take a `pg_dump` backup before
  upgrading from any v2.x install.
- **Required Postgres backend for production**: SQLite remains
  supported for dev/POC, but `kms_data_keys` + the audit chain
  expect Postgres semantics for indexed lookups.
- **Container runs as non-root uid 65532** with read-only root
  filesystem and dropped capabilities. Operators with custom
  init-containers writing to `/` must mount tmpfs/emptyDir.

### ✨ Added — Epic #26 phases

- **P0 — Container hygiene**: Chainguard distroless base
  (digest-pinned), Trivy CVE scan, Syft SBOM, cosign keyless
  signing via GitHub OIDC, multi-arch (amd64+arm64) manifest
  inspection.
- **P1 — Postgres backend**: `asyncpg` driver, Alembic migrations,
  optional `APP_MIGRATIONS_AUTO_APPLY=false` for Helm Job mode,
  bank-grade privilege model (no SUPERUSER, no CREATE EXTENSION).
- **P2 — Encrypted secrets at rest**: `EncryptedString`
  `TypeDecorator` over `LargeBinary`, per-org `kms_data_keys` with
  LRU cache, 5 KMS backends (`fernet` for dev, `aws_kms`,
  `vault_transit`, `azure_kv`, `gcp_kms`), root-key rotation CLI
  (`python -m server.crypto rotate-root`), forward-only column
  migration with KMS-aware backfill.
- **P3 — OIDC SSO**: `authlib`-based Authorization Code + PKCE +
  state + nonce, JIT user/`OrganizationMember` provisioning with
  claim-mapped roles (`APP_OIDC_GROUP_TO_ROLE`), 15-minute access
  TTL + 8-hour refresh, IdP-validated refresh path with userinfo
  caching, logout redirect to IdP `end_session_endpoint`. Presets
  for Keycloak, Okta, Azure AD.
- **P4 — Helm chart**: `charts/pfactory/` with PSS-restricted
  security contexts, default-deny NetworkPolicy + 443 egress
  allowlist, ExternalSecret templates for 4 backends, optional
  bundled Postgres `StatefulSet` for POC mode, `customCABundle`
  for TLS-intercepting corporate proxies, schema-validated
  `values.yaml`.
- **P5 — Audit hardening**: SHA-256 hash chain on every audit-log
  write, NDJSON + CSV streaming export at `/api/audit/export`,
  air-gappable external verifier (`python -m server.audit
  verify-chain`), GDPR Art. 17 erasure that re-hashes the chain so
  `verify-chain` continues to pass, daily retention job (default
  13 months = SOC 2 12 + buffer).
- **P6 — Observability**: `structlog` JSON-to-stdout with
  ISO-8601 timestamps + `request_id` binding, correlation-ID
  middleware (`X-Request-ID`) with `httpx` propagation, Prometheus
  `/metrics` with cardinality-capped `handler` labels (route
  templates, not raw paths), optional `METRICS_SCRAPE_TOKEN`
  bearer gate, Helm `ServiceMonitor` template, pre-built Grafana
  dashboard JSON (7 panels).
- **P7 — Evidence + ship-readiness drills**: SOC 2 evidence pack
  (CC1-CC9 + A1 + C1), GDPR DPIA + data-flow diagram, STRIDE
  threat model, 4-cloud-path deployment runbook (EKS+RDS / AKS+
  Azure Postgres / GKE+Cloud SQL / vanilla K8s+Vault), v0.x → v3.0
  upgrade guide, three executable drill scripts
  (`backup-restore.sh`, `upgrade-in-place.sh`, `image-mirroring.sh`)
  with `--dry-run` modes.

### 📚 Documentation

New operator runbooks under `guides/`:
- `guides/operations/audit-trail.md`
- `guides/operations/encrypted-secrets-dr.md`
- `guides/operations/image-mirroring.md`
- `guides/operations/kms-rotation-runbook.md`
- `guides/operations/observability.md`
- `guides/operations/oidc-setup.md`
- `guides/deployment/helm-install.md`
- `guides/deployment/runbook.md`
- `guides/deployment/upgrade.md`
- `guides/compliance/soc2-evidence.md`
- `guides/compliance/dpia-data-flow.md`
- `guides/security/threat-model.md`
- `guides/observability/grafana-pfactory.json`

### 🧪 CI

11 acceptance jobs gate every PR (≈2000 tests total):
`backend (ruff + pytest)`, `docker (P0)`, `postgres (P1) × {15, 16}`,
`secrets (P2)`, `oidc (P3)`, `helm (P4)`, `audit (P5)`, `obs (P6)`,
`evidence (P7)`, `frontend (typecheck)`.

### ⚠ Documented v3.0 limitations (v3.1 follow-ups)

Tracked in `guides/compliance/soc2-evidence.md § Documented
limitations`. Each maps to a v3.1 Epic #35 issue:

1. Audit chain has no signed external anchor.
2. Revocation latency bounded by 15-minute access-token TTL (back-
   channel logout deferred).
3. FIPS 140-2/3 modules not validated.
4. No built-in OpenTelemetry distributed tracing.
5. Single-replica only (multi-replica via Redis pub/sub deferred).
6. LLM-call audit deferred to v3.1 LiteLLM gateway.

### ✨ Added
- **GitHub PR Review Integration**: End-to-end support for PR reviews including listing, fetching, posting reviews, checking new commits, and viewing logs via dedicated API endpoints.
- **PR Review WebSocket Events**: Real-time progress, completion, and error events via WebSocket for live feedback during PR reviews.
- **PR Action Endpoints**: Support for posting reviews, commenting, merging, assigning, and canceling PRs through backend API.
- **AI-Powered Conflict Resolution**: Enhanced "Fix Conflicts with AI" functionality with real git merge and AI resolution of conflict markers.
- **Task from Chat Feature**: Button in Insights chat to convert conversation into a structured task (title + PRD description) with editable preview.
- **Open in Browser**: New "Open in Browser" button in EditorPage that serves files with correct MIME types and asset URL rewriting.
- **QA Fixer Phase**: Added separate `qa_fixer` phase in phase configuration, allowing independent model and thinking settings.
- **Phase-Scaled Progress**: Monotonically increasing progress percentages across phases (planning 0–20%, coding 20–80%, QA 80–95%, complete 95–100%).
- **Terminal Persistence**: TerminalGrid now remains mounted across view switches to prevent stuck terminals and lost PTY connections.
- **Model & Token Metrics**: Display assistant model name on chat messages and show tokens/sec metrics after each response across all providers.
- **Dark Theme & UI Improvements**: Enhanced folder navigation, keyboard support (Enter/Backspace), HTML preview, progress labels, and overall dark theme consistency.

### 🛠️ Fixed
- **GitHub PR Connection Detection**: Fixed incorrect endpoint call (`window.API.github.checkGitHubConnection` → `window.API.checkGitHubConnection`).
- **AI Merge Conflict Resolution**: Fixed syntax error in `github.py` caused by AI-generated extra closing brace.
- **requireReviewBeforeCoding Sync**: Ensured field is written to `task_metadata.json` when editing tasks.
- **Email Notifications**: Fixed silent failure under legacy token auth by populating default user context.
- **Build Progress & Subtask Status**: Added fallback in `post_session_processing` to detect new commits and force-update status.
- **File Serving 404s**: Resolved `404` errors for `/api/files/serve` by properly staging the endpoint and enabling public access with path-traversal protection.
- **Model Config Loss**: Fixed `UpdateModelConfigRequest` to preserve all fields (provider, profileId, model, thinkingLevel, temperature).
- **Issue-to-Task Creation**: Fixed backend `TaskMetadata` model to include `githubIssueNumber`, `affectedFiles`, and `acceptanceCriteria`.
- **Sidebar Layout**: Restored proper layout and spacing in sidebar components.

### 🔧 Changed
- **Project Renaming**: Renamed from "Claude Code Manager Web" to **PFactory** across UI, navigation, and documentation.
- **MCP Template Filtering**: Removed redundant and duplicate quick templates (filesystem, fetch, github, gitlab) that conflict with native tools.
- **Hardcoded Model Values**: Replaced inline model/thinking defaults with shared constants to ensure user-configured settings take effect.
- **Git Ignore Safety**: Added `.pfactory-security.json` and `.pfactory-status` to `.gitignore` during project init and unstage during merges.
- **CLI Detection Optimization**: Improved speed using `shutil.which` and `npm package.json` parsing instead of slow Node.js startup (~4s → <50ms).

### 📦 Updated
- **README.md**: Updated project documentation with fixed GitHub URL, removed non-existent files, and added Docker deployment guide.
- **Phase Progress Logic**: Refactored progress logic to prevent backward jumps between phases using defined phase ranges.