"""
GitLab Provider Implementation
==============================

Implements the GitProvider protocol for GitLab using standard HTTP/REST APIs.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import httpx

from .protocol import (
    FanoutCommentsMixin,
    IssueComment,
    IssueData,
    IssueFilters,
    IssueRef,
    LabelData,
    PRData,
    PRFilters,
    ProviderCommentError,
    ProviderType,
    ReviewData,
    as_issue_int,
    oldest_first,
    to_utc,
)

logger = logging.getLogger(__name__)

# GitLab's Notes API caps `per_page` at 100. The page cap bounds a thread read
# (20 x 100 = 2000 notes) instead of paging forever; hitting it is an error.
_COMMENT_PAGE_SIZE = 100
_COMMENT_MAX_PAGES = 20

# The same per-page cap applies to the issue and merge request lists.
_LIST_PAGE_SIZE = 100


@dataclass
class GitLabProvider(FanoutCommentsMixin):
    """
    GitLab implementation of the GitProvider protocol.
    Works with both gitlab.com and self-hosted GitLab CE/EE instances.
    """

    _repo: str  # Format: "owner/repo" or "group/subgroup/repo"
    # repr=False: the dataclass-generated __repr__ is rendered by traceback
    # frames, f-string logging and error-reporting payloads, so a reprable
    # credential field writes a live PAT to any of those (Factory#372).
    _token: str | None = field(default=None, repr=False)
    _base_url: str = "https://gitlab.com"
    _project_dir: str | None = None

    def __post_init__(self):
        # Url-encode path with subgroup support
        self._project_id = self._repo.replace("/", "%2F")
        self._headers = {}
        if self._token:
            self._headers["PRIVATE-TOKEN"] = self._token

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.GITLAB

    @property
    def repo(self) -> str:
        return self._repo

    # -------------------------------------------------------------------------
    # Helper to construct clients
    # -------------------------------------------------------------------------
    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            headers=self._headers,
            timeout=30.0,
            # Factory#825: explicit, not inherited from httpx's default. These
            # requests carry PRIVATE-TOKEN, which httpx does NOT strip across a
            # redirect (unlike Authorization), so a 302 from _base_url would
            # hand the PAT to the target host in full.
            follow_redirects=False,
        )

    # -------------------------------------------------------------------------
    # Pull (Merge) Request Operations
    # -------------------------------------------------------------------------
    async def fetch_pr(self, number: int) -> PRData:
        """Fetch GitLab Merge Request details."""
        async with self._client() as client:
            # Fetch MR basic details
            mr_resp = await client.get(
                f"/api/v4/projects/{self._project_id}/merge_requests/{number}"
            )
            mr_resp.raise_for_status()
            mr_data = mr_resp.json()

            # Fetch MR diffs
            diff_resp = await client.get(
                f"/api/v4/projects/{self._project_id}/merge_requests/{number}/diffs"
            )
            diffs = []
            unified_diff = ""
            if diff_resp.status_code == 200:
                diffs = diff_resp.json()
                unified_diff = "\n".join([d.get("diff", "") for d in diffs])

            # Map changed files list
            files = []
            additions = 0
            deletions = 0
            for d in diffs:
                # Approximate additions/deletions from raw diff markers if needed
                file_diff = d.get("diff", "")
                file_adds = file_diff.count("\n+")
                file_dels = file_diff.count("\n-")
                additions += file_adds
                deletions += file_dels
                files.append(
                    {
                        "path": d.get("new_path") or d.get("old_path"),
                        "additions": file_adds,
                        "deletions": file_dels,
                        "type": "modified"
                        if not d.get("new_file") and not d.get("deleted_file")
                        else ("added" if d.get("new_file") else "deleted"),
                    }
                )

            return PRData(
                number=mr_data["iid"],
                title=mr_data["title"],
                body=mr_data.get("description") or "",
                author=mr_data.get("author", {}).get("username", ""),
                state="merged"
                if mr_data.get("state") == "merged"
                else ("open" if mr_data.get("state") == "opened" else "closed"),
                source_branch=mr_data.get("source_branch") or "",
                target_branch=mr_data.get("target_branch") or "",
                additions=additions,
                deletions=deletions,
                changed_files=len(files),
                files=files,
                diff=unified_diff,
                url=mr_data.get("web_url") or "",
                created_at=self._parse_datetime(mr_data.get("created_at")),
                updated_at=self._parse_datetime(mr_data.get("updated_at")),
                labels=mr_data.get("labels") or [],
                reviewers=[r.get("username", "") for r in mr_data.get("reviewers", [])]
                if mr_data.get("reviewers")
                else [],
                is_draft=mr_data.get("work_in_progress")
                or mr_data.get("draft")
                or False,
                mergeable=mr_data.get("merge_status") == "can_be_merged",
                provider=ProviderType.GITLAB,
                raw_data=mr_data,
            )

    async def fetch_prs(self, filters: PRFilters | None = None) -> list[PRData]:
        """Fetch merge requests list with optional filters."""
        filters = filters or PRFilters()
        params: dict[str, Any] = {}

        if filters.state == "open":
            params["state"] = "opened"
        elif filters.state in ("closed", "merged"):
            params["state"] = filters.state

        # Filtered by GitLab, so the limit counts matching rows only.
        if filters.labels:
            params["labels"] = ",".join(filters.labels)
        if filters.base_branch:
            params["target_branch"] = filters.base_branch
        if filters.head_branch:
            params["source_branch"] = filters.head_branch

        async with self._client() as client:
            mr_list = await self._list_up_to(
                client, "merge_requests", params, filters.limit
            )

            results = []
            for mr in mr_list:
                # Fetch full MR details (including diffs) for conformance
                try:
                    full_pr = await self.fetch_pr(mr["iid"])
                    results.append(full_pr)
                except Exception as e:
                    logger.error(
                        f"Error fetching GitLab MR details for iid {mr.get('iid')}: {e}"
                    )

            return results

    async def fetch_pr_diff(self, number: int) -> str:
        """Fetch the MR unified diff."""
        pr = await self.fetch_pr(number)
        return pr.diff

    async def post_review(self, pr_number: int, review: ReviewData) -> int:
        """Post a code review with inline findings to GitLab Merge Request."""
        async with self._client() as client:
            # Post main review body comment as a note
            note_payload = {"body": review.body}
            note_resp = await client.post(
                f"/api/v4/projects/{self._project_id}/merge_requests/{pr_number}/notes",
                json=note_payload,
            )
            note_resp.raise_for_status()
            note_id = note_resp.json()["id"]

            # Post each inline finding as a discussion thread
            for finding in review.findings:
                if finding.file and finding.line:
                    # In GitLab, position is needed for MR reviews
                    # To post discussion correctly, we can submit details
                    disc_payload = {
                        "body": f"**[{finding.severity.upper()}] {finding.title}**\n{finding.description}\n\n*Category: {finding.category}*",
                        "position": {
                            "position_type": "text",
                            "new_path": finding.file,
                            "new_line": finding.line,
                            "base_sha": "HEAD",  # Fallbacks
                            "start_sha": "HEAD",
                            "head_sha": "HEAD",
                        },
                    }
                    try:
                        disc_resp = await client.post(
                            f"/api/v4/projects/{self._project_id}/merge_requests/{pr_number}/discussions",
                            json=disc_payload,
                        )
                        # If complex position parameter fails due to SHA mismatches, fallback to a standard note comment
                        if disc_resp.status_code != 201:
                            fallback_payload = {
                                "body": f"**[{finding.severity.upper()}] {finding.title}** on `{finding.file}:L{finding.line}`\n{finding.description}"
                            }
                            await client.post(
                                f"/api/v4/projects/{self._project_id}/merge_requests/{pr_number}/notes",
                                json=fallback_payload,
                            )
                    except Exception as e:
                        logger.error(f"Error posting GitLab discussion: {e}")

            return note_id

    async def create_pr(
        self,
        source_branch: str,
        target_branch: str,
        title: str,
        body: str = "",
        draft: bool = False,
    ) -> dict[str, Any]:
        """Open a GitLab Merge Request and return its metadata.

        Returns a dict with at least: number (iid), web_url, source_branch,
        target_branch, draft. Matches the shape consumed by the
        create_pr_from_task route in apps/web-server/server/routes/tasks.py.
        """
        # GitLab uses "Draft: " title prefix to mark a draft MR (the dedicated
        # `draft` boolean works only on newer GitLab versions; the prefix is
        # universally supported and matches what the web UI does).
        effective_title = (
            f"Draft: {title}"
            if draft and not title.lower().startswith("draft:")
            else title
        )
        payload = {
            "source_branch": source_branch,
            "target_branch": target_branch,
            "title": effective_title,
            "description": body or "",
        }
        async with self._client() as client:
            resp = await client.post(
                f"/api/v4/projects/{self._project_id}/merge_requests",
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "number": data.get("iid"),
                "web_url": data.get("web_url") or "",
                "source_branch": data.get("source_branch") or source_branch,
                "target_branch": data.get("target_branch") or target_branch,
                "draft": bool(data.get("draft"))
                or effective_title.lower().startswith("draft:"),
            }

    async def merge_pr(
        self,
        pr_number: int,
        merge_method: str = "merge",
        commit_title: str | None = None,
    ) -> bool:
        """Merge a GitLab merge request."""
        payload: dict[str, Any] = {}
        if commit_title:
            payload["merge_commit_message"] = commit_title
        if merge_method == "squash":
            payload["squash"] = True

        async with self._client() as client:
            resp = await client.put(
                f"/api/v4/projects/{self._project_id}/merge_requests/{pr_number}/merge",
                json=payload,
            )
            return resp.status_code in (200, 202)

    async def close_pr(self, pr_number: int, comment: str | None = None) -> bool:
        """Close GitLab Merge Request without merging."""
        if comment:
            await self.add_comment(str(pr_number), comment)

        async with self._client() as client:
            resp = await client.put(
                f"/api/v4/projects/{self._project_id}/merge_requests/{pr_number}",
                json={"state_event": "close"},
            )
            return resp.status_code == 200

    async def enable_auto_merge(
        self, pr_number: int, merge_method: str = "squash"
    ) -> bool:
        """Not yet implemented for GitLab (RFC-0011 #637).

        GitLab's "merge when pipeline succeeds" maps here, but is deferred — the
        low-tier auto-merge fast path is GitHub-first for now.
        """
        raise NotImplementedError(
            "enable_auto_merge is not implemented for the GitLab provider yet; "
            "use the merge_policy decision + manual/CI merge for GitLab MRs."
        )

    # -------------------------------------------------------------------------
    # Issue Operations
    # -------------------------------------------------------------------------
    async def fetch_issue(self, number: IssueRef) -> IssueData:
        """Fetch a GitLab issue by its IID."""
        iid = as_issue_int(number, "GitLab")
        async with self._client() as client:
            resp = await client.get(
                f"/api/v4/projects/{self._project_id}/issues/{iid}"
            )
            resp.raise_for_status()
            issue = resp.json()
            return self._parse_issue_data(issue)

    async def fetch_issues(
        self, filters: IssueFilters | None = None
    ) -> list[IssueData]:
        """Fetch issues with optional filters."""
        filters = filters or IssueFilters()
        params: dict[str, Any] = {}

        if filters.state == "open":
            params["state"] = "opened"
        elif filters.state == "closed":
            params["state"] = "closed"

        # Filtered by GitLab, so the limit counts matching issues only.
        if filters.labels:
            params["labels"] = ",".join(filters.labels)

        async with self._client() as client:
            issues = await self._list_up_to(client, "issues", params, filters.limit)
        return [self._parse_issue_data(issue) for issue in issues]

    async def _list_up_to(
        self,
        client: httpx.AsyncClient,
        resource: str,
        params: dict[str, Any],
        limit: int,
    ) -> list[dict[str, Any]]:
        """Read up to ``limit`` rows of a project list, following ``x-next-page``.

        Reads one row past the limit where there is one, so a cut is logged.
        Rows are keyed by ``iid``: a new item shifts the pages and repeats a row.
        """
        if limit <= 0:
            return []
        rows: dict[int, dict[str, Any]] = {}
        page: str | None = "1"
        while page and len(rows) <= limit:
            resp = await client.get(
                f"/api/v4/projects/{self._project_id}/{resource}",
                params={**params, "per_page": _LIST_PAGE_SIZE, "page": page},
            )
            resp.raise_for_status()
            seen = len(rows)
            rows.update((row["iid"], row) for row in resp.json())
            # A page with nothing new ends the read: a repeating server must not loop.
            page = resp.headers.get("x-next-page") if len(rows) > seen else None
        if len(rows) > limit:
            logger.warning(
                "GitLab %s list cut at limit=%d; more match the filters",
                resource,
                limit,
            )
        return list(rows.values())[:limit]

    async def create_issue(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
        assignees: list[str] | None = None,
    ) -> IssueData:
        """Create a new GitLab issue."""
        payload: dict[str, Any] = {"title": title, "description": body}
        if labels:
            payload["labels"] = ",".join(labels)

        # GitLab requires assignee_ids, so we fetch usernames to resolve IDs if provided
        # For simplicity in testing, we send plain assignee_ids if we have them or fall back
        async with self._client() as client:
            if assignees:
                assignee_ids = []
                for username in assignees:
                    user_resp = await client.get(
                        "/api/v4/users", params={"username": username}
                    )
                    if user_resp.status_code == 200 and user_resp.json():
                        assignee_ids.append(user_resp.json()[0]["id"])
                if assignee_ids:
                    payload["assignee_ids"] = assignee_ids

            resp = await client.post(
                f"/api/v4/projects/{self._project_id}/issues", json=payload
            )
            resp.raise_for_status()
            return self._parse_issue_data(resp.json())

    async def close_issue(self, number: IssueRef, comment: str | None = None) -> bool:
        """Close GitLab issue."""
        iid = as_issue_int(number, "GitLab")
        if comment:
            await self.add_comment(number, comment)

        async with self._client() as client:
            resp = await client.put(
                f"/api/v4/projects/{self._project_id}/issues/{iid}",
                json={"state_event": "close"},
            )
            return resp.status_code == 200

    async def reopen_issue(self, number: IssueRef) -> bool:
        """Reopen GitLab issue."""
        iid = as_issue_int(number, "GitLab")
        async with self._client() as client:
            resp = await client.put(
                f"/api/v4/projects/{self._project_id}/issues/{iid}",
                json={"state_event": "reopen"},
            )
            return bool(resp.status_code == httpx.codes.OK)

    async def add_comment(self, issue_or_pr_number: IssueRef, body: str) -> int:
        """Add a general comment to an issue or merge request."""
        iid = as_issue_int(issue_or_pr_number, "GitLab")
        # Try merge request notes first, if not found or failed, try issues notes
        async with self._client() as client:
            mr_resp = await client.post(
                f"/api/v4/projects/{self._project_id}/merge_requests/{iid}/notes",
                json={"body": body},
            )
            if mr_resp.status_code == 201:
                return mr_resp.json()["id"]

            issue_resp = await client.post(
                f"/api/v4/projects/{self._project_id}/issues/{iid}/notes",
                json={"body": body},
            )
            issue_resp.raise_for_status()
            return issue_resp.json()["id"]

    async def update_pr_comment(
        self, pr_number: int, comment_id: int | str, body: str
    ) -> None:
        """Rewrite one note of a merge request; an issue's notes are not reachable."""
        iid = as_issue_int(pr_number, "GitLab")
        note_id = as_issue_int(comment_id, "GitLab")  # nothing else in the path
        async with self._client() as client:
            resp = await client.put(
                f"/api/v4/projects/{self._project_id}/merge_requests/{iid}/notes/{note_id}",
                json={"body": body},
            )
            resp.raise_for_status()

    async def fetch_comments(
        self, issue_number: IssueRef, since: datetime | None = None
    ) -> list[IssueComment]:
        """Read one issue's notes (Factory#375); see :meth:`_fetch_notes`."""
        return await self._fetch_notes("issues", str(as_issue_int(issue_number, "GitLab")), since)

    async def fetch_pr_comments(
        self, pr_number: int, since: datetime | None = None
    ) -> list[IssueComment]:
        """Read one merge request's notes (Factory#3771); see :meth:`_fetch_notes`."""
        return await self._fetch_notes("merge_requests", str(pr_number), since)

    async def _fetch_notes(
        self, resource: str, issue_number: str, since: datetime | None
    ) -> list[IssueComment]:
        """Read one issue's or merge request's notes (Factory#375).

        ``resource`` is the GitLab path segment, ``issues`` or ``merge_requests``.

        GitLab's Notes API has no ``since`` parameter, so the narrowing lever is
        ordering: newest-first by ``updated_at`` means an incremental poll walks
        until it meets the cutoff and stops, typically inside the first page,
        rather than downloading the whole thread to discard most of it.

        System notes ("changed the description", label churn) are activity, not
        discussion, and are dropped — they would otherwise swamp the thread.
        ``activity_filter=only_comments`` does that server-side where the
        instance supports it; the ``system`` check below is the fallback for
        instances that ignore the parameter (GitLab ignores unknown params).
        """
        cutoff = to_utc(since) if since is not None else None
        collected: list[IssueComment] = []
        try:
            async with self._client() as client:
                for page in range(1, _COMMENT_MAX_PAGES + 1):
                    resp = await client.get(
                        f"/api/v4/projects/{self._project_id}/{resource}/{issue_number}/notes",
                        params={
                            "per_page": _COMMENT_PAGE_SIZE,
                            "page": page,
                            "order_by": "updated_at",
                            "sort": "desc",
                            "activity_filter": "only_comments",
                        },
                    )
                    resp.raise_for_status()
                    notes = resp.json() or []

                    for note in notes:
                        updated = self._parse_datetime(
                            note.get("updated_at") or note.get("created_at")
                        )
                        if cutoff is not None and to_utc(updated) <= cutoff:
                            return oldest_first(collected)
                        if note.get("system"):
                            continue
                        collected.append(self._parse_note(note, issue_number, resource))

                    if len(notes) < _COMMENT_PAGE_SIZE:
                        return oldest_first(collected)
        except ProviderCommentError:
            raise
        except Exception as exc:
            raise ProviderCommentError(
                f"GitLab comment read failed for issue {issue_number}: {exc}"
            ) from exc

        raise ProviderCommentError(
            f"GitLab comment read for issue {issue_number} exceeded "
            f"{_COMMENT_MAX_PAGES} pages; narrow the `since` window rather than "
            "accept a truncated thread"
        )

    def _parse_note(
        self, note: dict[str, Any], issue_number: str, resource: str = "issues"
    ) -> IssueComment:
        """Parse a GitLab note into the normalised shape."""
        author = note.get("author") or {}
        created = note.get("created_at")
        note_id = note.get("id", "")
        # Notes carry no web_url of their own; GitLab addresses them as an
        # anchor on the issue page.
        return IssueComment(
            id=str(note.get("id", "")),
            issue_number=issue_number,
            author=author.get("username", "") if isinstance(author, dict) else str(author),
            body=note.get("body") or "",
            created_at=self._parse_datetime(created),
            updated_at=self._parse_datetime(note.get("updated_at") or created),
            url=f"{self._base_url}/{self._repo}/-/{resource}/{issue_number}#note_{note_id}",
            provider=ProviderType.GITLAB,
            raw_data=note,
            avatar_url=str(author.get("avatar_url") or "") if isinstance(author, dict) else "",
        )

    # GitLab Duo's "alias" for delegation. The runner passes ``["Copilot"]``
    # to every provider; we treat that as the GitLab-specific Duo trigger
    # since this is a GitLab project. ``"Duo"`` is also accepted (case-
    # insensitive) for callers that want explicit naming.
    _DUO_ALIASES = frozenset({"copilot", "duo", "gitlab-duo"})

    async def assign_to_user(self, issue_number: IssueRef, assignees: list[str]) -> None:
        """Trigger a GitLab Duo Workflow against the issue (#98, V1.5).

        Mirrors the GitHub provider's ``assign_to_user`` contract: when
        ``"Copilot"`` (or ``"Duo"``) is in ``assignees``, dispatch the
        delegation. Other assignees fall back to regular GitLab issue
        assignment (assignee_ids).

        The Duo Workflow API expects an OAuth-Bearer-authenticated POST
        to ``/api/v4/ai/duo_workflows/workflows`` with at minimum
        ``goal``, ``project_id``, and ``issue_id``. We verified the
        endpoint surface live during the V1 smoke test (see #92
        comment trail).

        Silently no-ops on auth/entitlement failures (401/403) so the
        tracker can detect the missed assignment by re-reading the issue.
        """
        iid = as_issue_int(issue_number, "GitLab")
        if not assignees:
            return

        wants_duo = any(a.strip().lower() in self._DUO_ALIASES for a in assignees)
        regular_logins = [
            a for a in assignees if a.strip().lower() not in self._DUO_ALIASES
        ]

        if wants_duo:
            await self._trigger_duo_workflow(iid)

        # Regular GitLab assignment for any non-Duo usernames (mirrors the
        # behavior the GitHub provider has for non-Copilot users).
        if regular_logins:
            await self._assign_users(iid, regular_logins)

    async def _trigger_duo_workflow(self, issue_iid: int) -> None:
        """POST to /api/v4/ai/duo_workflows/workflows with the issue context.

        Uses ``Authorization: Bearer`` auth (the Duo endpoints reject
        ``PRIVATE-TOKEN`` — verified during V1 smoke testing). Caller
        must therefore have configured an OAuth-style token in the
        project's ``gitToken`` setting.
        """
        if not self._token:
            logger.warning(
                "[gitlab_provider] Duo Workflow requires a GitLab token; skipping assignment"
            )
            return

        # Resolve the GitLab project's numeric ID. The Duo endpoint wants
        # ``project_id`` as a string, but it'll accept the URL-encoded
        # path too — try the numeric form first since it's the canonical.
        project_numeric_id: str | None = None
        try:
            info = await self.get_repository_info()
            project_numeric_id = str(info.get("id"))
        except Exception as e:
            logger.warning(
                "[gitlab_provider] could not resolve project_id for Duo Workflow: %s",
                e,
            )
            # Fall back to the URL-encoded path; the API accepts both.
            project_numeric_id = self._project_id

        # Build a "goal" string the Duo agent can use as its prompt. The
        # per-service enrichment comment (posted by that service's
        # delegation_runner BEFORE this call) already lives on the issue, so a
        # short reference is sufficient — the Duo agent will read the issue
        # context itself. The service name is the one genuine per-service
        # identity in this otherwise-shared layer (Factory#157): each repo names
        # *itself* ("AIFactory"/"PFactory"/"TFactory"). Rather than fork the
        # file per service, it is parameterised via FACTORY_SERVICE_NAME so the
        # canonical stays byte-identical across the fleet and each service
        # supplies its own identity at runtime. The default is deliberately
        # neutral and behaviour-equivalent — the Duo agent reads the issue
        # regardless of the exact wording.
        service_name = os.environ.get("FACTORY_SERVICE_NAME", "the Factory")
        goal = (
            f"Implement the change requested in issue #{issue_iid}. "
            f"See the {service_name} enrichment comment on the issue for the "
            "structured implementation plan."
        )

        payload = {
            "goal": goal,
            "project_id": project_numeric_id,
            "issue_id": issue_iid,
            # Software development is the closest match to "go fix this
            # issue". Other definitions (`code_review`, `secret_detection_fp`)
            # are for narrower workflows.
            "workflow_definition": "software_development",
        }

        url = f"{self._base_url}/api/v4/ai/duo_workflows/workflows"
        bearer_headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        # follow_redirects: see _client() -- this POST carries the Duo bearer token.
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            resp = await client.post(url, headers=bearer_headers, json=payload)

        if resp.status_code in (200, 201):
            logger.info(
                "[gitlab_provider] Duo Workflow triggered for issue=%d (workflow id=%s)",
                issue_iid,
                resp.json().get("id", "?") if resp.content else "?",
            )
            return

        if resp.status_code in (401, 403):
            # Most likely no Duo seat on this token. Silent no-op so the
            # tracker can detect this by polling for the resulting MR.
            logger.warning(
                "[gitlab_provider] Duo Workflow returned %d for issue=%d — "
                "likely no Duo entitlement on the configured token",
                resp.status_code,
                issue_iid,
            )
            return

        # 4xx (other) / 5xx — log + return without raising. The runner's
        # post-call assignee re-check handles "did this actually fire?".
        logger.warning(
            "[gitlab_provider] Duo Workflow returned %d for issue=%d: %s",
            resp.status_code,
            issue_iid,
            (resp.text or "")[:200],
        )

    async def _assign_users(self, issue_iid: int, usernames: list[str]) -> None:
        """Assign a regular GitLab issue to one or more users by username."""
        async with self._client() as client:
            assignee_ids: list[int] = []
            for username in usernames:
                user_resp = await client.get(
                    "/api/v4/users", params={"username": username}
                )
                if user_resp.status_code == 200 and user_resp.json():
                    assignee_ids.append(user_resp.json()[0]["id"])
            if not assignee_ids:
                return
            await client.put(
                f"/api/v4/projects/{self._project_id}/issues/{issue_iid}",
                json={"assignee_ids": assignee_ids},
            )

    # -------------------------------------------------------------------------
    # Label Operations
    # -------------------------------------------------------------------------
    async def apply_labels(self, issue_or_pr_number: IssueRef, labels: list[str]) -> None:
        """Add labels to MR or Issue."""
        iid = as_issue_int(issue_or_pr_number, "GitLab")
        async with self._client() as client:
            # Try MR update first, then issue update
            mr_resp = await client.put(
                f"/api/v4/projects/{self._project_id}/merge_requests/{iid}",
                json={"add_labels": ",".join(labels)},
            )
            if mr_resp.status_code != 200:
                await client.put(
                    f"/api/v4/projects/{self._project_id}/issues/{iid}",
                    json={"add_labels": ",".join(labels)},
                )

    async def remove_labels(self, issue_or_pr_number: IssueRef, labels: list[str]) -> None:
        """Remove labels from MR or Issue."""
        iid = as_issue_int(issue_or_pr_number, "GitLab")
        async with self._client() as client:
            mr_resp = await client.put(
                f"/api/v4/projects/{self._project_id}/merge_requests/{iid}",
                json={"remove_labels": ",".join(labels)},
            )
            if mr_resp.status_code != 200:
                await client.put(
                    f"/api/v4/projects/{self._project_id}/issues/{iid}",
                    json={"remove_labels": ",".join(labels)},
                )

    async def create_label(self, label: LabelData) -> None:
        """Create a new label in the repository."""
        payload = {
            "name": label.name,
            "color": label.color,
            "description": label.description,
        }
        async with self._client() as client:
            await client.post(
                f"/api/v4/projects/{self._project_id}/labels", json=payload
            )

    async def list_labels(self) -> list[LabelData]:
        """List all project labels."""
        async with self._client() as client:
            resp = await client.get(f"/api/v4/projects/{self._project_id}/labels")
            resp.raise_for_status()
            labels_list = resp.json()
            return [
                LabelData(
                    name=lbl["name"],
                    color=lbl.get("color") or "#909090",
                    description=lbl.get("description") or "",
                )
                for lbl in labels_list
            ]

    # -------------------------------------------------------------------------
    # Repository operations
    # -------------------------------------------------------------------------
    async def get_repository_info(self) -> dict[str, Any]:
        """Fetch general repository/project information."""
        async with self._client() as client:
            resp = await client.get(f"/api/v4/projects/{self._project_id}")
            resp.raise_for_status()
            return resp.json()

    async def get_default_branch(self) -> str:
        """Get project's default branch name."""
        info = await self.get_repository_info()
        return info.get("default_branch") or "main"

    async def check_permissions(self, username: str) -> str:  # noqa: PLR0911, PLR0912 - explicit security gates
        """Evaluate a user's access level in GitLab (admin, write, read, none).

        Only the member whose username is exactly `username` (ignoring case)
        counts, inherited members included. Anything unclear is `none`.
        """
        if not username:
            return "none"
        try:
            async with self._client() as client:
                # `username=` is GitLab's exact lookup; the member list's
                # `query=` is a search whose first hit may be somebody else.
                resp = await client.get("/api/v4/users", params={"username": username})
                if resp.status_code != httpx.codes.OK:
                    logger.warning("GitLab user lookup: HTTP %s", resp.status_code)
                users = resp.json() if resp.status_code == httpx.codes.OK else None
                if not isinstance(users, list) or len(users) != 1:
                    return "none"
                user = users[0]
                if not isinstance(user, dict) or type(user.get("id")) is not int:
                    return "none"
                name = user.get("username")
                if not isinstance(name, str) or name.lower() != username.lower():
                    return "none"
                resp = await client.get(
                    f"/api/v4/projects/{self._project_id}/members/all/{user['id']}"
                )
                # 404 is the ordinary "not a member" answer.
                if resp.status_code not in (httpx.codes.OK, httpx.codes.NOT_FOUND):
                    logger.warning("GitLab member lookup: HTTP %s", resp.status_code)
                member = resp.json() if resp.status_code == httpx.codes.OK else None
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("GitLab permission lookup failed: %s", type(exc).__name__)
            return "none"
        if not isinstance(member, dict) or type(member.get("id")) is not int:
            return "none"
        if (member["id"], member.get("username")) != (user["id"], name):
            return "none"
        # `state` is the account; `membership_state` (Premium) can be "awaiting".
        if member.get("state") != "active" or member.get("membership_state") not in (
            None,
            "active",
        ):
            return "none"
        # An expired membership can stay listed until GitLab's daily cleanup.
        expires_at = member.get("expires_at")
        try:
            expired = expires_at is not None and (
                date.fromisoformat(expires_at) <= datetime.now(UTC).date()
            )
        except (TypeError, ValueError):
            expired = True
        if expired:
            return "none"
        access_level = member.get("access_level")
        if type(access_level) is not int:
            return "none"
        # GitLab Access levels: Guest=10, Reporter=20, Developer=30, Maintainer=40, Owner=50
        if access_level >= 40:
            return "admin"
        if access_level >= 30:
            return "write"
        if access_level >= 10:
            return "read"
        return "none"

    # -------------------------------------------------------------------------
    # Low-level REST Operations
    # -------------------------------------------------------------------------
    async def api_get(self, endpoint: str, params: dict[str, Any] | None = None) -> Any:
        async with self._client() as client:
            resp = await client.get(endpoint, params=params)
            resp.raise_for_status()
            return resp.json()

    async def api_post(self, endpoint: str, data: dict[str, Any] | None = None) -> Any:
        async with self._client() as client:
            resp = await client.post(endpoint, json=data)
            resp.raise_for_status()
            return resp.json()

    # -------------------------------------------------------------------------
    # Formatting utilities
    # -------------------------------------------------------------------------
    def _parse_issue_data(self, issue: dict[str, Any]) -> IssueData:
        return IssueData(
            number=str(issue["iid"]),
            title=issue["title"],
            body=issue.get("description") or "",
            author=issue.get("author", {}).get("username", ""),
            state="closed" if issue.get("state") == "closed" else "open",
            labels=issue.get("labels") or [],
            created_at=self._parse_datetime(issue.get("created_at")),
            updated_at=self._parse_datetime(issue.get("updated_at")),
            url=issue.get("web_url") or "",
            assignees=[a.get("username", "") for a in issue.get("assignees", [])]
            if issue.get("assignees")
            else [],
            milestone=issue.get("milestone", {}).get("title")
            if issue.get("milestone")
            else None,
            provider=ProviderType.GITLAB,
            raw_data=issue,
        )

    def _parse_datetime(self, val: str | None) -> datetime:
        if not val:
            return datetime.now(UTC)
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00"))
        except Exception:
            return datetime.now(UTC)
