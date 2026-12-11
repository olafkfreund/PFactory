---
status: approved
issue: 1160
intent: intent/2026-12-09-1160-remove-pr-review-trigger.md
---

# Spec: PFactory stops offering a PR review it cannot run

## Design

Option (a) from the #1160 intent: delete the AI-review feature end to end. Results only ever came from the missing runner, so the read-only review views, GET review and new-commits, go too. Approve and Merge were shown only for an approved AI review (`PRDetail.tsx:258-262`, `isReadyToMerge`), so no user ever saw them. They go with the review UI. Their backend routes stay.

**Backend**
- Delete `apps/web-server/server/services/pr_review_service.py`.
- In `apps/web-server/server/routes/github.py`, delete:
  - the `PRReviewRequest` and `PostPRReviewRequest` models;
  - `POST /prs/{n}/review`, `GET /prs/{n}/review` and `DELETE /prs/{n}/review`;
  - `POST /prs/{n}/post-review` and `POST /prs/{n}/cancel`;
  - `GET /prs/{n}/logs` and `GET /prs/{n}/new-commits`.
  Then drop the imports this leaves unused.
- In `apps/web-server/server/services/pr_data_service.py`, delete the review-only functions: `_review_*_path`, `post_review_to_github`, `check_new_commits`, `get_review`, `delete_review`, `get_review_logs` and `_build_review_comment_body`. Fix the module docstring.
- Tests:
  - trim the review classes and the `pr_review_service` reset from `tests/test_pr_endpoints.py`;
  - delete the `pr_review` lease test in `apps/web-server/tests/test_run_leases_routes.py`;
  - remove `pr_review_service.py` from the tuple in `apps/web-server/tests/test_project_env_allowlist.py`;
  - delete `test_env_file_cannot_restore_a_stripped_name` in `tests/test_runner_env_strip.py`. It tests `_load_env_file`, which lives only in the deleted service. The other tests there keep guarding `make_subprocess_env`.

**Frontend** (`apps/frontend-web/src`)
- Delete:
  - `stores/github/pr-review-store.ts`;
  - the review-only components (`ReviewStatusTree`, `ReviewFindings`, `FindingItem`, `FindingsSummary`, `SeverityGroupHeader`, `PRLogs`, `CollapsibleCard`);
  - `hooks/useFindingSelection.ts` and `constants/severity-config.ts`.
- Trim:
  - the review API (`lib/api-adapter.ts`, `shared/types/github-api.ts`, `shared/constants/ipc.ts`) and `stores/github/index.ts`;
  - the review state, handlers, props and badges in `useGitHubPRs.ts`, `GitHubPRs.tsx`, `PRDetail.tsx`, `PRList.tsx`, `usePRFiltering.ts` and `PRFilterBar.tsx`;
  - the barrels;
  - the review-only `prReview.*` keys in `shared/i18n/locales/{en,fr,pt-BR}/common.json`.
- PR detail keeps `PRHeader` and the description block.

## Alternatives rejected

- **Keep stored review results read-only (option b).** Nothing can produce new results, so it keeps a lot of code for data that cannot exist on a fresh install.
- **Restore a runner.** That's a new feature, and PR review belongs to AIFactory and TFactory.
- **Move Approve and Merge into the header.** That would be a new visible feature, never shown before. It belongs in its own issue if wanted.

## Risks

- A removed export is still imported somewhere. Typecheck, lint and the full frontend and backend test runs catch it.
- An i18n key still in use gets removed. Delete a key only after `git grep` shows no use. The locale parity test runs.

## Verification

- O1: `git grep` finds no `pr_review_service`, `runPRReview`, `pr-review-store`, `ReviewFindings` or `/review` route left in `apps/` or `tests/`.
- O2: frontend typecheck, lint and `npm test` pass, including `src/__tests__/project-routing.test.tsx`, which mocks `GitHubPRs`.
- O3: `tests/test_pr_endpoints.py` keeps its list, comment, merge and assign tests (it has no approve tests), and they pass, with `tests/test_github_plan_review.py`, `tests/test_runner_env_strip.py`, `apps/web-server/tests/test_run_leases_routes.py` and `test_project_env_allowlist.py`. The approve route is unchanged code.
