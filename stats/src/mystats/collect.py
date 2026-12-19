"""Collect my contribution history from GitHub.

Every run lists all commits, pull requests and reviews, which is cheap. The
detail of each one is only read as far back as the ``DetailWindow`` asks.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from mystats.client import ApiError, Client
from mystats.config import USERNAME, is_excluded
from mystats.models import (
    Commit,
    DetailWindow,
    FileChange,
    OwnerType,
    PullRequest,
    PullRequestCommit,
    Review,
    Snapshot,
)

log = logging.getLogger(__name__)

INACCESSIBLE = {403, 404, 409, 410, 451}
RESTRICTED_NOTE = (
    "Some contributions were to private repositories this token cannot read; "
    "they count towards totals but not languages or habits."
)
UNREADABLE_NOTE = "Some repositories could not be read; their commits are unclassified."

REPO_FIELDS = "repository { nameWithOwner owner { __typename login } }"
COLLECTION = """
query($login: String!, $from: DateTime!, $to: DateTime!%s) {
  user(login: $login) { contributionsCollection(from: $from, to: $to) { %s } }
}
"""

CREATED_QUERY = "query($login: String!) { user(login: $login) { createdAt } }"
CONTRIBUTIONS_QUERY = COLLECTION % (
    "",
    f"""
    restrictedContributionsCount
    contributionCalendar {{ weeks {{ contributionDays {{ date contributionCount }} }} }}
    commitContributionsByRepository(maxRepositories: 100) {{ {REPO_FIELDS} }}
    """,
)


def _paged_query(connection: str, fields: str) -> str:
    return COLLECTION % (
        ", $cursor: String",
        f"""
        {connection}(first: 100, after: $cursor) {{
          pageInfo {{ hasNextPage endCursor }}
          nodes {{ {fields} }}
        }}
        """,
    )


PULL_REQUESTS_QUERY = _paged_query(
    "pullRequestContributions",
    f"pullRequest {{ number createdAt mergedAt mergeCommit {{ oid }} {REPO_FIELDS} }}",
)
REVIEWS_QUERY = _paged_query(
    "pullRequestReviewContributions", f"occurredAt pullRequest {{ {REPO_FIELDS} }}"
)


def year_windows(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Split ``start`` to ``end`` by calendar year, as GraphQL allows at most a year."""
    return [
        (
            max(start, datetime(year, 1, 1, tzinfo=UTC)),
            min(end, datetime(year, 12, 31, 23, 59, 59, tzinfo=UTC)),
        )
        for year in range(start.year, end.year + 1)
    ]


def owner_type(owner: dict[str, Any]) -> OwnerType:
    if owner["login"].lower() == USERNAME:
        return "own"
    return "org" if owner["__typename"] == "Organization" else "external"


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _pages(
    client: Client, query: str, variables: dict[str, Any], connection: str
) -> Iterator[dict[str, Any]]:
    cursor = None
    while True:
        data = client.graphql(query, {**variables, "cursor": cursor})
        page = data["user"]["contributionsCollection"][connection]
        # A pull request I can no longer see comes back empty.
        yield from (node for node in page["nodes"] if node and node["pullRequest"])
        if not page["pageInfo"]["hasNextPage"]:
            return
        cursor = page["pageInfo"]["endCursor"]


def _collect_year(client: Client, snapshot: Snapshot, start: datetime, end: datetime) -> None:
    variables = {"login": USERNAME, "from": _iso(start), "to": _iso(end)}

    def see(repository: dict[str, Any]) -> str:
        name = repository["nameWithOwner"]
        snapshot.repositories.setdefault(name, owner_type(repository["owner"]))
        return name

    data = client.graphql(CONTRIBUTIONS_QUERY, variables)["user"]["contributionsCollection"]
    for week in data["contributionCalendar"]["weeks"]:
        for day in week["contributionDays"]:
            date = datetime.fromisoformat(day["date"]).date()
            snapshot.calendar[date] = day["contributionCount"]
    for item in data["commitContributionsByRepository"]:
        see(item["repository"])
    if data["restrictedContributionsCount"]:
        snapshot.restricted_contributions[start.year] = data["restrictedContributionsCount"]

    for node in _pages(client, PULL_REQUESTS_QUERY, variables, "pullRequestContributions"):
        pr = node["pullRequest"]
        snapshot.pull_requests.append(
            PullRequest(
                repo=see(pr["repository"]),
                number=pr["number"],
                created_at=pr["createdAt"],
                merged_at=pr["mergedAt"],
                merge_commit_sha=(pr["mergeCommit"] or {}).get("oid"),
            )
        )
    for node in _pages(client, REVIEWS_QUERY, variables, "pullRequestReviewContributions"):
        snapshot.reviews.append(
            Review(repo=see(node["pullRequest"]["repository"]), submitted_at=node["occurredAt"])
        )


def _files(payload: list[dict[str, Any]]) -> list[FileChange]:
    return [FileChange.model_validate(item) for item in payload]


def _collect_commits(client: Client, snapshot: Snapshot, window: DetailWindow) -> None:
    """My commits on each default branch, with their files where still needed."""
    params = {"author": USERNAME, "since": _iso(snapshot.account_created)}
    for index, repo in enumerate(snapshot.repositories, start=1):
        log.info("Reading commits from repository %d of %d", index, len(snapshot.repositories))
        try:
            items = list(client.paginate(f"/repos/{repo}/commits", params))
        except ApiError as error:
            if error.status not in INACCESSIBLE:
                raise
            if UNREADABLE_NOTE not in snapshot.notes:
                snapshot.notes.append(UNREADABLE_NOTE)
            continue
        for item in items:
            if len(item["parents"]) > 1:
                continue  # merge commits repeat changes made elsewhere
            commit = Commit(
                repo=repo, sha=item["sha"], authored_at=item["commit"]["author"]["date"]
            )
            if commit.authored_at >= window.files_since and not is_excluded(repo):
                try:
                    detail = client.get(f"/repos/{repo}/commits/{commit.sha}")
                    commit.files = _files(detail.get("files") or [])
                except ApiError as error:
                    if error.status not in INACCESSIBLE:
                        raise
            snapshot.commits.append(commit)


def _collect_pull_request_details(client: Client, snapshot: Snapshot, window: DetailWindow) -> None:
    for pr in snapshot.pull_requests:
        if not pr.merged_at or is_excluded(pr.repo):
            continue
        url = f"/repos/{pr.repo}/pulls/{pr.number}"
        try:
            if pr.merged_at >= window.pr_commits_since:
                pr.commits = [
                    PullRequestCommit(
                        sha=item["sha"],
                        authored_at=(item["commit"]["author"] or {}).get("date"),
                        author_login=(item["author"] or {}).get("login"),
                    )
                    for item in client.paginate(f"{url}/commits")
                ]
            if pr.merged_at >= window.files_since:
                pr.files = _files(list(client.paginate(f"{url}/files")))
        except ApiError as error:
            if error.status not in INACCESSIBLE:
                raise


def collect(client: Client, window: DetailWindow, now: datetime | None = None) -> Snapshot:
    created = client.graphql(CREATED_QUERY, {"login": USERNAME})["user"]["createdAt"]
    snapshot = Snapshot(account_created=created, retrieved_at=now or datetime.now(UTC))
    for start, end in year_windows(snapshot.account_created, snapshot.retrieved_at):
        log.info("Collecting contributions %s to %s", start.date(), end.date())
        _collect_year(client, snapshot, start, end)
    snapshot.repositories = dict(sorted(snapshot.repositories.items()))
    if snapshot.restricted_contributions:
        snapshot.notes.append(RESTRICTED_NOTE)

    _collect_commits(client, snapshot, window)
    _collect_pull_request_details(client, snapshot, window)
    return snapshot
