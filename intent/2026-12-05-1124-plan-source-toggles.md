---
status: approved
issue: 1124
author: olafkfreund
---

# Intent: project admins can turn plan sources on and off

## Problem

Project Settings → Plan sources lists the infra adapters and knowledge connectors (aws, azure, gcp,
kubernetes, openshift, backstage, confluence and more) read-only. Which of them run during plan
enrichment is decided for the whole deployment by two environment variables
(`PFACTORY_ENRICH_ADAPTERS`, `PFACTORY_ENRICH_CONNECTORS`). A project that should not be probed
against AWS, or should not get Confluence citations, has no way to say so: not in the UI, not over
the API, not from the MCP tools. The "enabled" badge on the Registry tab is a static catalogue
value and does not describe what the pipeline does.

## Proposed outcome

- A project admin switches an infra adapter or a knowledge connector off (and on again) for one
  project, in Project Settings → Plan sources → Registry.
- The next plan processed for that project skips the sources that are off. Other projects are
  not affected.
- The same read and write are available over REST and as MCP tools (Factory#3873 Phase D parity).
- Every change is written to the audit log with who, which project, which source and the new state.
- The Registry tab shows, per source, whether the deployment has it on and whether the project has
  it on, so the badge matches what the pipeline does.

## Affected users and systems

- Project admins (write), project viewers and members (read).
- PFactory web server (`apps/web-server`): new project-scoped endpoints, MCP stdio proxy.
- PFactory planning backend (`apps/backend/plan`): the enrichment stage.
- PFactory web UI (`apps/frontend-web`): the Registry tab.
- No cluster, chart, secret or gitops change.

## Constraints

- A project can only narrow what the deployment allows. The environment variables stay the
  deployment allowlist; a project cannot turn on a source the deployment has off.
- Writes need the project `admin` role; MCP writes need a write scope, not the read scope.
- No secret is stored, shown or accepted by the new endpoints or the UI.
- Credentials for the sources are deployment-wide today. Nothing in this change may let a project
  point a deployment credential at a host or space the project chooses.
- No database migration.
- Other teams edit `plan/service.py` and the settings UI in the same wave: keep the diff small.

## Open questions

None that block. Two are decided in the spec and flagged for the owner there:
editing a source's settings per project, and toggles for templates and finding providers.
