---
status: approved
issue: 1124
author: olafkfreund
---

# Intent: let project admins turn plan sources on and off per project

## Problem

Project Settings → Plan sources lists the infra adapters (aws, azure, gcp, kubernetes, openshift) and knowledge connectors (git_markdown, backstage, confluence, gitbook, notion, best-practices) read-only. Which of them run is decided once for the whole deployment, by `PFACTORY_ENRICH_ADAPTERS` and `PFACTORY_ENRICH_CONNECTORS` (`apps/backend/plan/service.py`). A project that does not want a source has no way to say so. It cannot keep its plans from probing a cluster or citing a wiki that does not apply to it, so an operator has to change the deployment for everyone. The portal, the CLI and the MCP have no way to change this either (Factory#3873 Phase D parity).

## Proposed outcome

- **O1.** A project admin can turn off any source the deployment enables, for that project only, from Project Settings → Plan sources. The next processed plan for that project does not run the disabled sources, and other projects are unaffected.
- **O2.** The Plan sources list shows, per project, which sources the deployment enables and which this project has turned off.
- **O3.** A non-admin cannot change the setting (403), and each change is audited with who, which project, and the before and after lists.
- **O4.** The same read and change are available through the PFactory MCP server.

## Affected users and systems

- PFactory web-server (project settings, plan meta API), backend plan service (enrichment step), frontend Settings, MCP server.
- Project admins and operators.

## Constraints

- A project can only narrow what the deployment enables. It cannot turn on a source the deployment has not enabled, because that would let a project start probes that need operator credentials.
- Editing a provider's own settings (URLs, tokens, credentials) is out of scope here. Secrets stay outside the UI, as the issue asks; a follow-up issue holds that part.
- Existing projects keep today's behaviour (nothing disabled) without a migration step.

## Open questions

None. The scope choice (narrow only, no settings editing) is made above under the bulk-run approval.
