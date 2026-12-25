"""
Azure DevOps Provider Implementation
====================================

Implements the GitProvider protocol for Azure DevOps using standard REST APIs.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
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

# ADO caps the work-item comments endpoint at $top=200 and pages with an opaque
# continuationToken. The page cap bounds a thread read (10 x 200 = 2000
# comments) instead of following tokens forever; hitting it is an error.
_COMMENT_PAGE_SIZE = 200
_COMMENT_MAX_PAGES = 10
# Work-item comments are still preview-only in the 7.1 surface.
_COMMENT_API_VERSION = "7.1-preview.4"


# Work item state categories that mean the item is no longer open work. State
# names differ per process and per work item type; the categories do not.
_FINISHED_CATEGORIES = ("Completed", "Removed")


def _wiql_literal(value: str) -> str:
    """Render ``value`` as a WIQL single-quoted string literal.

    WIQL is a query language with no parameter binding: the REST endpoint takes
    one opaque ``query`` string, so a value that reaches a WHERE clause has to be
    interpolated. Interpolating it raw is an injection (Factory#721) — the Azure
    DevOps project name is tenant-supplied configuration (RFC-0020), and a name
    containing ``'`` closes the literal early and the rest of the name becomes
    query syntax.

    Escaping is therefore the fix, and WIQL follows T-SQL: a single quote inside
    a literal is written twice. Doubling every quote leaves no way out of the
    literal, so the value can only ever be compared as data.

    WIQL has no statement separator and the endpoint accepts exactly one SELECT,
    so the ceiling on this bug was reading work items the caller's own PAT could
    already read. It is still an injection and it still gets closed.

    OWASP: A03:2021 Injection.
    """
    return "'" + value.replace("'", "''") + "'"


@dataclass
class AzureDevOpsProvider(FanoutCommentsMixin):
    """
    Azure DevOps implementation of the GitProvider protocol.
    Works with dev.azure.com.
    """

    _repo: str  # Repository ID or Name
    # repr=False for the same reason as GitLabProvider._token (Factory#372):
    # a credential field in a dataclass __repr__ reaches every traceback frame
    # and debug log that renders the provider.
    _pat: str | None = field(default=None, repr=False)
    _organization: str | None = None
    _project: str | None = None
    _base_url: str = "https://dev.azure.com"
    _project_dir: str | None = None
    _finished_cache: dict[str, dict[str, str]] | None = field(default=None, repr=False)

    def __post_init__(self):
        # Fallback parsing organization and project from repo string if needed
        # (For example, if repo matches "org/proj/repo-name")
        self._headers = {}
        if self._pat:
            # Basic Authentication with PAT
            encoded_pat = base64.b64encode(f":{self._pat}".encode()).decode()
            self._headers["Authorization"] = f"Basic {encoded_pat}"

        # Resolve organization and project
        self._org = self._organization or "default-org"
        self._proj = self._project or "default-project"
        self._repo_id = self._repo

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.AZURE_DEVOPS

    @property
    def repo(self) -> str:
        return self._repo

    # -------------------------------------------------------------------------
    # Helper to construct clients
    # -------------------------------------------------------------------------
    def _client(self) -> httpx.AsyncClient:
        # Factory#825: explicit, not inherited from httpx's default. self._headers
        # carries the Basic-auth PAT, so a 302 from _base_url must not be chased.
        return httpx.AsyncClient(headers=self._headers, timeout=30.0, follow_redirects=False)

    def _patch_client(self) -> httpx.AsyncClient:
        """``_client()`` plus the JSON-Patch content type the ADO write paths need.

        Four call sites built this inline. Factory#825 gave each of them a redirect
        posture to state and the repetition then crossed the hub's clone budget; one
        factory is also one place for that posture to be right.
        """
        headers = {**self._headers, "Content-Type": "application/json-patch+json"}
        return httpx.AsyncClient(headers=headers, timeout=30.0, follow_redirects=False)

    # -------------------------------------------------------------------------
    # Pull Request Operations
    # -------------------------------------------------------------------------
    async def fetch_pr(self, number: int) -> PRData:
        """Fetch Azure DevOps Pull Request details."""
        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}/pullrequests/{number}?api-version=7.1"
        async with self._client() as client:
            resp = await client.get(url)
            resp.raise_for_status()
            pr_data = resp.json()

            # Attempt to retrieve iterative changes to count files/lines
            files = []
            unified_diff = ""
            additions = 0
            deletions = 0
            try:
                # Fetch PR iterations to get latest iteration changes
                iter_url = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}/pullrequests/{number}/iterations?api-version=7.1"
                iter_resp = await client.get(iter_url)
                if iter_resp.status_code == 200:
                    iterations = iter_resp.json().get("value", [])
                    if iterations:
                        latest_iter = iterations[-1]["id"]
                        changes_url = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}/pullrequests/{number}/iterations/{latest_iter}/changes?api-version=7.1"
                        changes_resp = await client.get(changes_url)
                        if changes_resp.status_code == 200:
                            change_entries = changes_resp.json().get(
                                "changeEntries", []
                            )
                            for entry in change_entries:
                                path = entry.get("item", {}).get("path", "")
                                change_type = entry.get("changeType", "edit")
                                files.append(
                                    {
                                        "path": path,
                                        "additions": 0,
                                        "deletions": 0,
                                        "type": change_type,
                                    }
                                )
            except Exception as e:
                logger.error(f"Error fetching ADO PR changes: {e}")

            # Map ADO status (active, completed, abandoned) to standard (open, merged, closed)
            status_map = {
                "active": "open",
                "completed": "merged",
                "abandoned": "closed",
            }
            # Factory#431: an absent or unrecognised ADO status used to become
            # "active" and then "open" -- two stacked defaults, both asserting
            # the PR is still open when we do not know that. A caller filtering
            # on state then acts on an invention. ADO can and does add statuses
            # ("notSet", "all"), and a provider is the wrong place to guess.
            raw_status = pr_data.get("status")
            state = status_map.get(raw_status or "", "unknown")
            if state == "unknown":
                logger.warning(
                    "Azure DevOps returned an unmapped PR status %r for PR %s; "
                    "reporting state='unknown' rather than assuming 'open'.",
                    raw_status,
                    pr_data.get("pullRequestId"),
                )

            return PRData(
                number=pr_data["pullRequestId"],
                title=pr_data["title"],
                body=pr_data.get("description") or "",
                author=pr_data.get("createdBy", {}).get("uniqueName")
                or pr_data.get("createdBy", {}).get("displayName")
                or "",
                state=state,
                source_branch=pr_data.get("sourceRefName", "").replace(
                    "refs/heads/", ""
                ),
                target_branch=pr_data.get("targetRefName", "").replace(
                    "refs/heads/", ""
                ),
                additions=additions,
                deletions=deletions,
                changed_files=len(files),
                files=files,
                diff=unified_diff,
                url=pr_data.get("_links", {}).get("web", {}).get("href") or "",
                created_at=self._parse_datetime(pr_data.get("creationDate")),
                updated_at=self._parse_datetime(pr_data.get("creationDate")),
                labels=[lbl["name"] for lbl in pr_data.get("labels", [])]
                if pr_data.get("labels")
                else [],
                reviewers=[
                    r.get("uniqueName") or r.get("displayName")
                    for r in pr_data.get("reviewers", [])
                ]
                if pr_data.get("reviewers")
                else [],
                is_draft=pr_data.get("isDraft") or False,
                mergeable=pr_data.get("mergeStatus") == "succeeded",
                provider=ProviderType.AZURE_DEVOPS,
                raw_data=pr_data,
            )

    async def fetch_prs(self, filters: PRFilters | None = None) -> list[PRData]:
        """Fetch list of Azure DevOps pull requests."""
        filters = filters or PRFilters()

        # Map state filter
        status = "active"
        if filters.state == "merged":
            status = "completed"
        elif filters.state == "closed":
            status = "abandoned"
        elif filters.state == "all":
            status = "all"

        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}/pullrequests?searchCriteria.status={status}&api-version=7.1"
        async with self._client() as client:
            resp = await client.get(url)
            resp.raise_for_status()
            prs_list = resp.json().get("value", [])

            results = []
            for pr in prs_list[: filters.limit]:
                # Filter by branches
                source = pr.get("sourceRefName", "").replace("refs/heads/", "")
                target = pr.get("targetRefName", "").replace("refs/heads/", "")
                if filters.base_branch and target != filters.base_branch:
                    continue
                if filters.head_branch and source != filters.head_branch:
                    continue

                full_pr = await self.fetch_pr(pr["pullRequestId"])
                results.append(full_pr)
            return results

    async def fetch_pr_diff(self, number: int) -> str:
        """Diff retrieval stub for Azure DevOps."""
        # ADO does not have a single plain text unified diff API endpoint.
        # We return empty or parsed diff entries.
        pr = await self.fetch_pr(number)
        return pr.diff

    async def post_review(self, pr_number: int, review: ReviewData) -> int:
        """Submit a review review thread with comments to ADO Pull Request."""
        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}/pullrequests/{pr_number}/threads?api-version=7.1"

        # In ADO, threads contain a list of comments.
        # Let's post the main review comments.
        main_thread = {
            "comments": [
                {
                    "parentCommentId": 0,
                    "content": review.body,
                    "commentType": "system" if review.event == "approve" else "text",
                }
            ],
            "status": "fixed" if review.event == "approve" else "active",
        }

        async with self._client() as client:
            resp = await client.post(url, json=main_thread)
            resp.raise_for_status()
            thread_id = resp.json()["id"]

            # Submit each inline code finding as a separate conversation thread
            for finding in review.findings:
                if finding.file and finding.line:
                    inline_thread = {
                        "comments": [
                            {
                                "parentCommentId": 0,
                                "content": f"**[{finding.severity.upper()}] {finding.title}**\n{finding.description}\n\n*Category: {finding.category}*",
                                "commentType": "text",
                            }
                        ],
                        "threadContext": {
                            "filePath": finding.file,
                            "rightFileStart": {"line": finding.line, "offset": 1},
                            "rightFileEnd": {"line": finding.line, "offset": 50},
                        },
                        "status": "active",
                    }
                    try:
                        await client.post(url, json=inline_thread)
                    except Exception as e:
                        logger.error(f"Error posting ADO inline finding: {e}")

            return thread_id

    async def merge_pr(
        self,
        pr_number: int,
        merge_method: str = "merge",
        commit_title: str | None = None,
    ) -> bool:
        """Complete/Merge Azure DevOps PR."""
        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}/pullrequests/{pr_number}?api-version=7.1"
        payload = {
            "status": "completed",
            "lastMergeSourceCommit": {
                "commitId": ""  # Should be filled if doing strict optimistic locking
            },
            "completionOptions": {
                "mergeStrategy": merge_method,
                "bypassPolicy": True,
                "deleteSourceBranch": True,
            },
        }
        # First retrieve the PR to get the correct lastMergeSourceCommit ID
        pr = await self.fetch_pr(pr_number)
        last_commit = pr.raw_data.get("lastMergeSourceCommit", {}).get("commitId")
        if last_commit:
            payload["lastMergeSourceCommit"]["commitId"] = last_commit

        async with self._client() as client:
            resp = await client.patch(url, json=payload)
            return resp.status_code == 200

    async def close_pr(self, pr_number: int, comment: str | None = None) -> bool:
        """Abandon/Close Azure DevOps PR without merging."""
        if comment:
            await self.add_comment(str(pr_number), comment)

        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}/pullrequests/{pr_number}?api-version=7.1"
        async with self._client() as client:
            resp = await client.patch(url, json={"status": "abandoned"})
            return resp.status_code == 200

    async def enable_auto_merge(
        self, pr_number: int, merge_method: str = "squash"
    ) -> bool:
        """Not yet implemented for Azure DevOps (RFC-0011 #637).

        ADO's auto-complete (completionOptions on the PR) maps here, but is
        deferred — the low-tier auto-merge fast path is GitHub-first for now.
        """
        raise NotImplementedError(
            "enable_auto_merge is not implemented for the Azure DevOps provider "
            "yet; use the merge_policy decision + manual/CI completion for ADO PRs."
        )

    # -------------------------------------------------------------------------
    # Issue (Work Item) Operations
    # -------------------------------------------------------------------------
    async def fetch_issue(self, number: IssueRef) -> IssueData:
        """Fetch an Azure DevOps work item."""
        wi = await self._fetch_work_item(number)
        return self._parse_work_item(wi, await self._finished_states())

    async def _fetch_work_item(self, number: IssueRef) -> dict[str, Any]:
        iid = as_issue_int(number, "Azure DevOps")
        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/wit/workitems/{iid}?api-version=7.1"
        async with self._client() as client:
            resp = await client.get(url)
            resp.raise_for_status()
            item: dict[str, Any] = resp.json()
            return item

    async def _finished_states(self) -> dict[str, dict[str, str]]:
        """Finished states per work item type, as ``{type: {state: category}}``.

        One request per provider instance; works for custom processes too.
        """
        if self._finished_cache is None:
            project = f"{self._base_url}/{self._org}/{self._proj}"
            url = f"{project}/_apis/wit/workitemtypes?api-version=7.1"
            async with self._client() as client:
                resp = await client.get(url)
                resp.raise_for_status()
                types = resp.json().get("value") or []
            self._finished_cache = {
                t["name"]: {
                    s["name"]: s["category"]
                    for s in t.get("states") or []
                    if s.get("category") in _FINISHED_CATEGORIES
                }
                for t in types
            }
            if not any(self._finished_cache.values()):
                logger.warning(
                    "Azure DevOps project %s lists no finished work item states; "
                    "every item reads as open",
                    self._proj,
                )
        return self._finished_cache

    async def fetch_issues(
        self, filters: IssueFilters | None = None
    ) -> list[IssueData]:
        """Fetch issues using WIQL (Work Item Query Language) queries."""
        filters = filters or IssueFilters()
        url = (
            f"{self._base_url}/{self._org}/{self._proj}/_apis/wit/wiql?api-version=7.1"
        )

        # Build WIQL state filter, per work item type: one type's finished
        # state name may be another type's open one.
        state_condition = ""
        # Looked up for every state: a failure inside the per-item loop below
        # would be logged and would silently drop the item.
        states_by_type = await self._finished_states()
        if filters.state in ("open", "closed"):
            finished = [
                (
                    _wiql_literal(wi_type),
                    ", ".join(_wiql_literal(state) for state in states),
                )
                for wi_type, states in states_by_type.items()
                if states
            ]
            if filters.state == "open":
                state_condition = " ".join(
                    f"AND ([System.WorkItemType] <> {t} OR [System.State] NOT IN ({s}))"
                    for t, s in finished
                )
            elif finished:
                matches = " OR ".join(
                    f"([System.WorkItemType] = {t} AND [System.State] IN ({s}))"
                    for t, s in finished
                )
                state_condition = f"AND ({matches})"
            else:
                return []

        wiql_query = f"""
        SELECT [System.Id], [System.Title], [System.State]
        FROM workitems
        WHERE [System.TeamProject] = {_wiql_literal(self._proj)}
        {state_condition}
        ORDER BY [System.CreatedDate] DESC
        """

        async with self._client() as client:
            resp = await client.post(url, json={"query": wiql_query})
            resp.raise_for_status()
            wi_refs = resp.json().get("workItems", [])

            results = []
            for ref in wi_refs[: filters.limit]:
                try:
                    full_wi = await self.fetch_issue(ref["id"])
                    results.append(full_wi)
                except Exception as e:
                    logger.error(f"Error fetching full ADO workitem details: {e}")
            return results

    async def create_issue(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
        assignees: list[str] | None = None,
    ) -> IssueData:
        """Create a new Azure DevOps work item (Issue)."""
        # Creation uses JSON Patch (Content-Type: application/json-patch+json)
        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/wit/workitems/$Issue?api-version=7.1"
        patch = [
            {"op": "add", "path": "/fields/System.Title", "value": title},
            {"op": "add", "path": "/fields/System.Description", "value": body},
        ]
        if assignees:
            patch.append(
                {
                    "op": "add",
                    "path": "/fields/System.AssignedTo",
                    "value": assignees[0],
                }
            )

        if labels:
            patch.append(
                {"op": "add", "path": "/fields/System.Tags", "value": "; ".join(labels)}
            )

        # Read before creating: a failed lookup must not follow a successful POST.
        finished = await self._finished_states()
        async with self._patch_client() as client:
            resp = await client.post(url, json=patch)
            resp.raise_for_status()
            return self._parse_work_item(resp.json(), finished)

    async def reopen_issue(self, number: IssueRef) -> bool:
        """Not supported: reopening needs a target state the caller cannot name."""
        raise NotImplementedError("reopen_issue is not supported for Azure DevOps")

    async def close_issue(self, number: IssueRef, comment: str | None = None) -> bool:
        """Close an ADO work item."""
        wi_id = as_issue_int(number, "Azure DevOps")
        try:
            item = await self.fetch_issue(number)
        except httpx.HTTPStatusError as e:
            logger.error(f"Cannot close ADO work item {wi_id}: {e}")
            return False
        if item.state == "closed":
            return True
        wi_type = item.raw_data.get("fields", {}).get("System.WorkItemType", "")
        states = (await self._finished_states()).get(wi_type, {})
        completed = [name for name, cat in states.items() if cat == "Completed"]
        if not completed:
            logger.error(
                "Cannot close ADO work item %d: type %r has no Completed state",
                wi_id,
                wi_type,
            )
            return False
        target = "Closed" if "Closed" in completed else completed[0]

        # Only now: a closing comment must not land on an item that is not being closed.
        if comment:
            await self.add_comment(number, comment)

        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/wit/workitems/{wi_id}?api-version=7.1"
        patch = [{"op": "add", "path": "/fields/System.State", "value": target}]
        async with self._patch_client() as client:
            resp = await client.patch(url, json=patch)
            return resp.status_code == 200

    async def add_comment(self, issue_or_pr_number: IssueRef, body: str) -> int:
        """Add comment to ADO pull request or work item."""
        iid = as_issue_int(issue_or_pr_number, "Azure DevOps")
        # Try PR comment first, if fails then try work item comment
        url_pr = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}/pullrequests/{iid}/threads?api-version=7.1"
        thread = {
            "comments": [
                {"parentCommentId": 0, "content": body, "commentType": "text"}
            ],
            "status": "active",
        }
        async with self._client() as client:
            resp_pr = await client.post(url_pr, json=thread)
            if resp_pr.status_code == 200 or resp_pr.status_code == 201:
                return resp_pr.json()["id"]

            # Fallback to workitem comments API
            url_wi = f"{self._base_url}/{self._org}/{self._proj}/_apis/wit/workitems/{iid}/comments?api-version=7.1"
            resp_wi = await client.post(url_wi, json={"text": body})
            resp_wi.raise_for_status()
            return resp_wi.json()["id"]

    async def fetch_comments(
        self, issue_number: IssueRef, since: datetime | None = None
    ) -> list[IssueComment]:
        """Read a work item's comment thread (Factory#375).

        The ADO comments endpoint has no ``since`` parameter either, so the
        narrowing lever is the same as GitLab's: ``order=desc`` returns newest
        first and the walk stops at the cutoff, so an incremental poll costs one
        page. Pagination is by opaque ``continuationToken``, not page number.
        """
        issue_number = str(as_issue_int(issue_number, "Azure DevOps"))
        cutoff = to_utc(since) if since is not None else None
        url = (
            f"{self._base_url}/{self._org}/{self._proj}"
            f"/_apis/wit/workItems/{issue_number}/comments"
        )
        collected: list[IssueComment] = []
        token: str | None = None

        try:
            async with self._client() as client:
                for _page in range(_COMMENT_MAX_PAGES):
                    params: dict[str, Any] = {
                        "api-version": _COMMENT_API_VERSION,
                        "$top": _COMMENT_PAGE_SIZE,
                        "order": "desc",
                    }
                    if token:
                        params["continuationToken"] = token

                    resp = await client.get(url, params=params)
                    resp.raise_for_status()
                    payload = resp.json() or {}

                    for comment in payload.get("comments") or []:
                        updated = self._parse_datetime(
                            comment.get("modifiedDate") or comment.get("createdDate")
                        )
                        if cutoff is not None and to_utc(updated) <= cutoff:
                            return oldest_first(collected)
                        collected.append(self._parse_comment(comment, issue_number))

                    token = payload.get("continuationToken")
                    if not token:
                        return oldest_first(collected)
        except ProviderCommentError:
            raise
        except Exception as exc:
            raise ProviderCommentError(
                f"Azure DevOps comment read failed for work item {issue_number}: {exc}"
            ) from exc

        raise ProviderCommentError(
            f"Azure DevOps comment read for work item {issue_number} exceeded "
            f"{_COMMENT_MAX_PAGES} pages; narrow the `since` window rather than "
            "accept a truncated thread"
        )

    async def fetch_pr_comments(
        self, pr_number: int, since: datetime | None = None
    ) -> list[IssueComment]:
        """Read a pull request's thread comments (Factory#3771).

        The threads endpoint has no ``since`` and no paging cursor, so ``since``
        is applied client side. Deleted threads and comments are skipped. Raises
        :class:`ProviderCommentError` rather than returning a partial thread.
        """
        cutoff = to_utc(since) if since is not None else None
        url = (
            f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/"
            f"{self._repo_id}/pullrequests/{pr_number}/threads"
        )
        try:
            async with self._client() as client:
                resp = await client.get(url, params={"api-version": "7.1"})
                resp.raise_for_status()
                payload = resp.json() or {}
        except Exception as exc:
            raise ProviderCommentError(
                f"Azure DevOps comment read failed for pull request {pr_number}: {exc}"
            ) from exc

        collected: list[IssueComment] = []
        for thread in payload.get("value") or []:
            if thread.get("isDeleted"):
                continue
            for comment in thread.get("comments") or []:
                if comment.get("isDeleted"):
                    continue
                parsed = self._parse_thread_comment(comment, pr_number, thread.get("id"))
                if cutoff is not None and to_utc(parsed.updated_at) <= cutoff:
                    continue
                collected.append(parsed)
        return oldest_first(collected)

    def _parse_thread_comment(
        self, comment: dict[str, Any], pr_number: int, thread_id: Any
    ) -> IssueComment:
        """Parse one PR thread comment (``author``/``content``/``publishedDate`` keys).

        A comment id is only unique within its thread (every thread starts at 1),
        so the stable identifier is ``<thread>.<comment>`` and ``threadId`` is kept
        in ``raw_data`` for consumers that need to reply into the thread.
        """
        author = comment.get("author") or {}
        published = comment.get("publishedDate")
        return IssueComment(
            id=f"{thread_id}.{comment.get('id', '')}",
            issue_number=str(pr_number),
            author=(author.get("uniqueName") or author.get("displayName") or "")
            if isinstance(author, dict)
            else str(author),
            body=comment.get("content") or "",
            created_at=self._parse_datetime(published),
            updated_at=self._parse_datetime(comment.get("lastContentUpdatedDate") or published),
            url="",
            provider=ProviderType.AZURE_DEVOPS,
            raw_data={**comment, "threadId": thread_id},
            avatar_url=self._avatar_url(author),
        )

    @staticmethod
    def _avatar_url(identity: Any) -> str:
        """The avatar link on an ADO identity (``_links.avatar.href``), or ""."""
        links = identity.get("_links") if isinstance(identity, dict) else None
        avatar = links.get("avatar") if isinstance(links, dict) else None
        href = avatar.get("href") if isinstance(avatar, dict) else None
        return href if isinstance(href, str) else ""

    def _parse_comment(self, comment: dict[str, Any], issue_number: str) -> IssueComment:
        """Parse an ADO work item comment into the normalised shape."""
        created_by = comment.get("createdBy") or {}
        created = comment.get("createdDate")
        # The 7.1-preview.4 payload keys the identifier `commentId`; the schema
        # definition calls it `id`. Both are read so neither spelling loses it.
        comment_id = comment.get("commentId")
        if comment_id is None:
            comment_id = comment.get("id", "")
        return IssueComment(
            id=str(comment_id),
            issue_number=issue_number,
            author=(created_by.get("uniqueName") or created_by.get("displayName") or "")
            if isinstance(created_by, dict)
            else str(created_by),
            body=comment.get("text") or "",
            created_at=self._parse_datetime(created),
            updated_at=self._parse_datetime(comment.get("modifiedDate") or created),
            url=comment.get("url") or "",
            provider=ProviderType.AZURE_DEVOPS,
            raw_data=comment,
            avatar_url=self._avatar_url(created_by),
        )

    async def assign_to_user(self, issue_number: IssueRef, assignees: list[str]) -> None:
        """Permanent stub — ADO has no autonomous coding agent."""
        raise NotImplementedError(
            "Azure DevOps has no autonomous coding agent equivalent to "
            "GitHub Copilot Coding Agent or GitLab Duo Workflow."
        )

    # -------------------------------------------------------------------------
    # Label Operations
    # -------------------------------------------------------------------------
    async def apply_labels(self, issue_or_pr_number: IssueRef, labels: list[str]) -> None:
        """Update tags on a work item or labels on a PR."""
        iid = as_issue_int(issue_or_pr_number, "Azure DevOps")
        # For simplicity, we implement tag updating on the work item
        try:
            wi = await self._fetch_work_item(iid)
            existing_tags = self._parse_work_item(wi, {}).labels
            all_tags = list(set(existing_tags + labels))

            url = f"{self._base_url}/{self._org}/{self._proj}/_apis/wit/workitems/{iid}?api-version=7.1"
            patch = [
                {
                    "op": "add",
                    "path": "/fields/System.Tags",
                    "value": "; ".join(all_tags),
                }
            ]
            async with self._patch_client() as client:
                await client.patch(url, json=patch)
        except Exception as e:
            logger.error(f"Error applying labels: {e}")

    async def remove_labels(self, issue_or_pr_number: IssueRef, labels: list[str]) -> None:
        """Remove tags from work item."""
        iid = as_issue_int(issue_or_pr_number, "Azure DevOps")
        try:
            wi = await self._fetch_work_item(iid)
            existing_tags = self._parse_work_item(wi, {}).labels
            filtered_tags = [t for t in existing_tags if t not in labels]

            url = f"{self._base_url}/{self._org}/{self._proj}/_apis/wit/workitems/{iid}?api-version=7.1"
            patch = [
                {
                    "op": "add",
                    "path": "/fields/System.Tags",
                    "value": "; ".join(filtered_tags),
                }
            ]
            async with self._patch_client() as client:
                await client.patch(url, json=patch)
        except Exception as e:
            logger.error(f"Error removing labels: {e}")

    async def create_label(self, label: LabelData) -> None:
        """Mock create label for ADO."""
        pass

    async def list_labels(self) -> list[LabelData]:
        """Mock list labels for ADO."""
        return []

    # -------------------------------------------------------------------------
    # Repository operations
    # -------------------------------------------------------------------------
    async def get_repository_info(self) -> dict[str, Any]:
        """Fetch general repository information."""
        url = f"{self._base_url}/{self._org}/{self._proj}/_apis/git/repositories/{self._repo_id}?api-version=7.1"
        async with self._client() as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.json()

    async def get_default_branch(self) -> str:
        """Get repository default branch name."""
        info = await self.get_repository_info()
        ref = info.get("defaultBranch") or "refs/heads/main"
        return ref.replace("refs/heads/", "")

    async def check_permissions(self, username: str) -> str:
        """Stub check permissions for ADO (admin, write, read, none)."""
        return "write"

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
    def _parse_work_item(
        self, wi: dict[str, Any], finished: dict[str, dict[str, str]]
    ) -> IssueData:
        fields = wi.get("fields", {})
        tags_str = fields.get("System.Tags") or ""
        labels = [t.strip() for t in tags_str.split(";")] if tags_str else []
        assignee = (
            fields.get("System.AssignedTo", {}).get("uniqueName")
            or fields.get("System.AssignedTo", {}).get("displayName")
            or ""
        )

        return IssueData(
            number=str(wi["id"]),
            title=fields.get("System.Title", ""),
            body=fields.get("System.Description") or "",
            author=fields.get("System.CreatedBy", {}).get("uniqueName")
            or fields.get("System.CreatedBy", {}).get("displayName")
            or "",
            state="closed"
            if fields.get("System.State")
            in finished.get(fields.get("System.WorkItemType"), {})
            else "open",
            labels=labels,
            created_at=self._parse_datetime(fields.get("System.CreatedDate")),
            updated_at=self._parse_datetime(fields.get("System.ChangedDate")),
            url=wi.get("_links", {}).get("html", {}).get("href") or "",
            assignees=[assignee] if assignee else [],
            milestone=fields.get("System.IterationPath"),
            provider=ProviderType.AZURE_DEVOPS,
            raw_data=wi,
        )

    def _parse_datetime(self, val: str | None) -> datetime:
        if not val:
            return datetime.now(UTC)
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00"))
        except Exception:
            return datetime.now(UTC)
