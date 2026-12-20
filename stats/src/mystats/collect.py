"""Collect my contribution history from GitHub.

Every run lists all commits, pull requests and reviews, which is cheap. The
detail of each one is only read as far back as the ``DetailWindow`` asks.

GitHub's contribution lists can leave out private work, giving only a yearly
count of what is missing. So private repositories are also looked up directly.
"""

from __future__ import annotations

import logging
from collections import Counter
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

INACCESSIBLE = {403, 404, 410, 451}
EMPTY_REPOSITORY = 409
RESTRICTED_NOTE = (
    "GitHub counts some private contributions that this token could not find; "
    "they are only included in the contributions total."
)
UNREADABLE_NOTE = (
    "Some repositories, commits or pull requests could not be read, "
    "so their figures are incomplete."
)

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


PULL_REQUEST_FIELDS = f"number createdAt mergedAt mergeCommit {{ oid }} {REPO_FIELDS}"
PULL_REQUESTS_QUERY = _paged_query(
    "pullRequestContributions", f"pullRequest {{ {PULL_REQUEST_FIELDS} }}"
)
REVIEWS_QUERY = _paged_query(
    "pullRequestReviewContributions", f"occurredAt pullRequest {{ {REPO_FIELDS} }}"
)

# GitHub's own list has one review for each pull request, so this does the same.
PRIVATE_QUERY = f"""
query($login: String!, $search: String!, $cursor: String) {{
  search(query: $search, type: ISSUE, first: 100, after: $cursor) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{
      ... on PullRequest {{
        {PULL_REQUEST_FIELDS}
        reviews(last: 1, author: $login) {{ nodes {{ submittedAt }} }}
      }}
    }}
  }}
}}
"""


def year_windows(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Split ``start`` to ``end`` by calendar year, as GraphQL allows at most a year."""
    return [
        (
            max(start, datetime(year, 1, 1, tzinfo=UTC)),
            min(end, datetime(year, 12, 31, 23, 59, 59, tzinfo=UTC)),
        )
        for year in range(start.year, end.year + 1)
    ]


def _see(snapshot: Snapshot, name: str, owner_kind: str) -> str:
    """Remember a repository and return its name."""
    owner: OwnerType = "org" if owner_kind == "Organization" else "external"
    if name.split("/")[0].lower() == USERNAME:
        owner = "own"
    snapshot.repositories.setdefault(name, owner)
    return name


def _note(snapshot: Snapshot, note: str) -> None:
    if note not in snapshot.notes:
        snapshot.notes.append(note)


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


def _see_node(snapshot: Snapshot, repository: dict[str, Any]) -> str:
    return _see(snapshot, repository["nameWithOwner"], repository["owner"]["__typename"])


def _pull_request(snapshot: Snapshot, node: dict[str, Any]) -> PullRequest:
    return PullRequest(
        repo=_see_node(snapshot, node["repository"]),
        number=node["number"],
        created_at=node["createdAt"],
        merged_at=node["mergedAt"],
        merge_commit_sha=(node["mergeCommit"] or {}).get("oid"),
    )


def _collect_year(client: Client, snapshot: Snapshot, start: datetime, end: datetime) -> None:
    variables = {"login": USERNAME, "from": _iso(start), "to": _iso(end)}

    data = client.graphql(CONTRIBUTIONS_QUERY, variables)["user"]["contributionsCollection"]
    for week in data["contributionCalendar"]["weeks"]:
        for day in week["contributionDays"]:
            date = datetime.fromisoformat(day["date"]).date()
            snapshot.calendar[date] = day["contributionCount"]
    for item in data["commitContributionsByRepository"]:
        _see_node(snapshot, item["repository"])
    if data["restrictedContributionsCount"]:
        snapshot.restricted_contributions[start.year] = data["restrictedContributionsCount"]

    for node in _pages(client, PULL_REQUESTS_QUERY, variables, "pullRequestContributions"):
        snapshot.pull_requests.append(_pull_request(snapshot, node["pullRequest"]))
    for node in _pages(client, REVIEWS_QUERY, variables, "pullRequestReviewContributions"):
        repo = _see_node(snapshot, node["pullRequest"]["repository"])
        snapshot.reviews.append(Review(repo=repo, submitted_at=node["occurredAt"]))


def _private_pull_requests(client: Client, search: str) -> Iterator[dict[str, Any]]:
    variables = {"login": USERNAME, "search": f"is:pr is:private {search}"}
    cursor = None
    while True:
        page = client.graphql(PRIVATE_QUERY, {**variables, "cursor": cursor})["search"]
        yield from (node for node in page["nodes"] if node)
        if not page["pageInfo"]["hasNextPage"]:
            return
        cursor = page["pageInfo"]["endCursor"]


def _collect_private(client: Client, snapshot: Snapshot) -> None:
    """Add private repositories, pull requests and reviews that GitHub did not list.

    Repositories it did list are skipped, as their work is already included.
    """
    listed = set(snapshot.repositories)
    for item in client.paginate("/user/repos", {"visibility": "private"}):
        _see(snapshot, item["full_name"], item["owner"]["type"])
    for pr in _private_pull_requests(client, f"author:{USERNAME}"):
        if pr["repository"]["nameWithOwner"] not in listed:
            snapshot.pull_requests.append(_pull_request(snapshot, pr))
    for pr in _private_pull_requests(client, f"reviewed-by:{USERNAME} -author:{USERNAME}"):
        if pr["repository"]["nameWithOwner"] not in listed and pr["reviews"]["nodes"]:
            repo = _see_node(snapshot, pr["repository"])
            submitted = pr["reviews"]["nodes"][0]["submittedAt"]
            snapshot.reviews.append(Review(repo=repo, submitted_at=submitted))


def _deduct_found(snapshot: Snapshot, listed: set[str]) -> None:
    """Reduce GitHub's count of unnamed private work by what was found directly."""
    found = Counter(c.authored_at.year for c in snapshot.commits if c.repo not in listed)
    found.update(p.created_at.year for p in snapshot.pull_requests if p.repo not in listed)
    found.update(r.submitted_at.year for r in snapshot.reviews if r.repo not in listed)
    snapshot.restricted_contributions = {
        year: count - found[year]
        for year, count in snapshot.restricted_contributions.items()
        if count > found[year]
    }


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
            if error.status == EMPTY_REPOSITORY:
                continue
            if error.status not in INACCESSIBLE:
                raise
            _note(snapshot, UNREADABLE_NOTE)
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
                    _note(snapshot, UNREADABLE_NOTE)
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
            _note(snapshot, UNREADABLE_NOTE)


def collect(client: Client, window: DetailWindow, now: datetime | None = None) -> Snapshot:
    created = client.graphql(CREATED_QUERY, {"login": USERNAME})["user"]["createdAt"]
    snapshot = Snapshot(account_created=created, retrieved_at=now or datetime.now(UTC))
    for start, end in year_windows(snapshot.account_created, snapshot.retrieved_at):
        log.info("Collecting contributions %s to %s", start.date(), end.date())
        _collect_year(client, snapshot, start, end)
    listed = set(snapshot.repositories)
    _collect_private(client, snapshot)
    snapshot.repositories = dict(sorted(snapshot.repositories.items()))

    _collect_commits(client, snapshot, window)
    _deduct_found(snapshot, listed)
    if snapshot.restricted_contributions:
        _note(snapshot, RESTRICTED_NOTE)
    _collect_pull_request_details(client, snapshot, window)
    return snapshot
