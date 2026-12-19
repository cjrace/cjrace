"""GitHub GraphQL and REST calls, returning validated records."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mystats.core.cache import ResponseCache
from mystats.core.http import ApiClient
from mystats.sources.github.models import (
    CalendarDay,
    Commit,
    FileChange,
    OwnerType,
    PullRequest,
    PullRequestCommit,
    Repository,
    Review,
)

MAX_FILES_PER_RESPONSE = 300

REPO_FIELDS = "nameWithOwner isPrivate isFork isArchived owner { __typename login }"

USER_QUERY = """
query($login: String!) { user(login: $login) { createdAt } }
"""

CONTRIBUTIONS_QUERY = f"""
query($login: String!, $from: DateTime!, $to: DateTime!) {{
  user(login: $login) {{
    contributionsCollection(from: $from, to: $to) {{
      restrictedContributionsCount
      contributionCalendar {{ weeks {{ contributionDays {{ date contributionCount }} }} }}
      commitContributionsByRepository(maxRepositories: 100) {{
        repository {{ {REPO_FIELDS} }}
        contributions {{ totalCount }}
      }}
    }}
  }}
}}
"""

PULL_REQUESTS_QUERY = f"""
query($login: String!, $from: DateTime!, $to: DateTime!, $cursor: String) {{
  user(login: $login) {{
    contributionsCollection(from: $from, to: $to) {{
      pullRequestContributions(first: 100, after: $cursor) {{
        pageInfo {{ hasNextPage endCursor }}
        nodes {{
          pullRequest {{
            number createdAt mergedAt mergeCommit {{ oid }}
            repository {{ {REPO_FIELDS} }}
          }}
        }}
      }}
    }}
  }}
}}
"""

REVIEWS_QUERY = f"""
query($login: String!, $from: DateTime!, $to: DateTime!, $cursor: String) {{
  user(login: $login) {{
    contributionsCollection(from: $from, to: $to) {{
      pullRequestReviewContributions(first: 100, after: $cursor) {{
        pageInfo {{ hasNextPage endCursor }}
        nodes {{
          occurredAt
          pullRequest {{ number repository {{ {REPO_FIELDS} }} }}
        }}
      }}
    }}
  }}
}}
"""


@dataclass
class YearContributions:
    calendar: list[CalendarDay] = field(default_factory=list)
    repositories: list[Repository] = field(default_factory=list)
    restricted: int = 0


def owner_type(owner: dict[str, Any], username: str) -> OwnerType:
    if (owner.get("login") or "").lower() == username.lower():
        return "own"
    return "org" if owner.get("__typename") == "Organization" else "external"


def parse_repository(node: dict[str, Any], username: str) -> Repository:
    return Repository(
        name_with_owner=node["nameWithOwner"],
        owner_type=owner_type(node.get("owner") or {}, username),
        is_private=bool(node.get("isPrivate")),
        is_fork=bool(node.get("isFork")),
        is_archived=bool(node.get("isArchived")),
    )


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _files(payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "filename": f.get("filename", ""),
            "additions": int(f.get("additions") or 0),
            "deletions": int(f.get("deletions") or 0),
        }
        for f in payload
    ]


class GitHubApi:
    """Typed access to the GitHub endpoints mystats needs."""

    def __init__(self, client: ApiClient, username: str, cache: ResponseCache | None = None):
        self.client = client
        self.username = username
        self.cache = cache or ResponseCache(None)

    # GraphQL -----------------------------------------------------------------

    def account_created(self) -> datetime:
        data = self.client.graphql(USER_QUERY, {"login": self.username})
        if not data.get("user"):
            raise ValueError(f"GitHub user {self.username!r} not found")
        return datetime.fromisoformat(data["user"]["createdAt"])

    def _window(self, start: datetime, end: datetime) -> dict[str, str]:
        return {"login": self.username, "from": _iso(start), "to": _iso(end)}

    def contributions(self, start: datetime, end: datetime) -> YearContributions:
        data = self.client.graphql(CONTRIBUTIONS_QUERY, self._window(start, end))
        collection = ((data.get("user") or {}).get("contributionsCollection")) or {}
        result = YearContributions(restricted=collection.get("restrictedContributionsCount") or 0)
        weeks = (collection.get("contributionCalendar") or {}).get("weeks") or []
        for week in weeks:
            for day in week.get("contributionDays") or []:
                result.calendar.append(
                    CalendarDay(date=day["date"], count=day["contributionCount"])
                )
        for item in collection.get("commitContributionsByRepository") or []:
            if item.get("repository"):
                result.repositories.append(parse_repository(item["repository"], self.username))
        return result

    def pull_requests(self, start: datetime, end: datetime) -> list[tuple[PullRequest, Repository]]:
        path = ["user", "contributionsCollection", "pullRequestContributions"]
        found = []
        for node in self.client.graphql_paginate(
            PULL_REQUESTS_QUERY, self._window(start, end), path
        ):
            pr = node.get("pullRequest")
            if not pr:
                continue
            repo = parse_repository(pr["repository"], self.username)
            found.append(
                (
                    PullRequest(
                        repo=repo.name_with_owner,
                        number=pr["number"],
                        created_at=pr["createdAt"],
                        merged_at=pr.get("mergedAt"),
                        merge_commit_sha=(pr.get("mergeCommit") or {}).get("oid"),
                    ),
                    repo,
                )
            )
        return found

    def reviews(self, start: datetime, end: datetime) -> list[tuple[Review, Repository]]:
        path = ["user", "contributionsCollection", "pullRequestReviewContributions"]
        found = []
        for node in self.client.graphql_paginate(REVIEWS_QUERY, self._window(start, end), path):
            pr = node.get("pullRequest")
            if not pr:
                continue
            repo = parse_repository(pr["repository"], self.username)
            found.append(
                (
                    Review(
                        repo=repo.name_with_owner,
                        pr_number=pr["number"],
                        submitted_at=node["occurredAt"],
                    ),
                    repo,
                )
            )
        return found

    # REST --------------------------------------------------------------------

    def commits(self, repo: str, since: datetime) -> list[Commit]:
        """Commits on the default branch authored by the user."""
        params = {"author": self.username, "since": _iso(since), "per_page": 100}
        commits = []
        for item in self.client.paginate(f"repos/{repo}/commits", params):
            author = (item.get("commit") or {}).get("author") or {}
            if not author.get("date"):
                continue
            commits.append(
                Commit(
                    repo=repo,
                    sha=item["sha"],
                    authored_at=author["date"],
                    parents=len(item.get("parents") or []),
                )
            )
        return commits

    def commit_files(self, repo: str, sha: str) -> tuple[list[FileChange], bool]:
        key = self.cache.key(repo, sha)
        cached = self.cache.get("commit-files", key)
        if cached is None:
            payload = self.client.get_json(f"repos/{repo}/commits/{sha}")
            cached = _files(payload.get("files") or [])
            self.cache.set("commit-files", key, cached)
        files = [FileChange.model_validate(f) for f in cached]
        return files, len(files) >= MAX_FILES_PER_RESPONSE

    def pull_request_files(self, pr: PullRequest) -> tuple[list[FileChange], bool]:
        key = self.cache.key(pr.repo, pr.number, pr.merge_commit_sha)
        cached = self.cache.get("pr-files", key) if pr.merged_at else None
        if cached is None:
            cached = _files(
                list(
                    self.client.paginate(
                        f"repos/{pr.repo}/pulls/{pr.number}/files", {"per_page": 100}
                    )
                )
            )
            if pr.merged_at:
                self.cache.set("pr-files", key, cached)
        files = [FileChange.model_validate(f) for f in cached]
        return files, len(files) >= 3000

    def pull_request_commits(self, pr: PullRequest) -> list[PullRequestCommit]:
        key = self.cache.key(pr.repo, pr.number, pr.merge_commit_sha)
        cached = self.cache.get("pr-commits", key) if pr.merged_at else None
        if cached is None:
            cached = []
            for item in self.client.paginate(
                f"repos/{pr.repo}/pulls/{pr.number}/commits", {"per_page": 100}
            ):
                author = (item.get("commit") or {}).get("author") or {}
                cached.append(
                    {
                        "sha": item["sha"],
                        "authored_at": author.get("date"),
                        "author_login": (item.get("author") or {}).get("login"),
                    }
                )
            if pr.merged_at:
                self.cache.set("pr-commits", key, cached)
        return [PullRequestCommit.model_validate(c) for c in cached]
