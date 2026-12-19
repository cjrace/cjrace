"""Collect a full GitHub snapshot for one account.

The whole history is rebuilt on every run. GitHub retains it, and immutable
responses (commit and merged pull request details) come from the response cache,
so repeat runs only fetch what is new.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from mystats.core.cache import ResponseCache
from mystats.core.config import Settings
from mystats.core.http import ApiClient, ApiError, RateLimitError
from mystats.core.models import Coverage
from mystats.sources.github.api import GitHubApi
from mystats.sources.github.models import GitHubSnapshot, Repository

log = logging.getLogger(__name__)

INACCESSIBLE = {403, 404, 409, 410, 451}


@dataclass(frozen=True)
class DetailWindow:
    """Work older than this is listed and counted, but its detail is not read."""

    files_since: datetime
    pr_commits_since: datetime

    def needs_files(self, when: datetime) -> bool:
        return when >= self.files_since

    def needs_pr_commits(self, when: datetime) -> bool:
        return when >= self.pr_commits_since


def year_windows(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Split ``start``-``end`` into calendar-year windows (GraphQL allows at most a year)."""
    windows = []
    year = start.year
    while year <= end.year:
        window_start = max(start, datetime(year, 1, 1, tzinfo=UTC))
        window_end = min(end, datetime(year, 12, 31, 23, 59, 59, tzinfo=UTC))
        if window_start < window_end:
            windows.append((window_start, window_end))
        year += 1
    return windows


def collect(
    api: GitHubApi,
    settings: Settings,
    now: datetime | None = None,
    window: DetailWindow | None = None,
) -> GitHubSnapshot:
    now = now or datetime.now(UTC)
    created = api.account_created()
    coverage = Coverage(source="github", retrieved_at=now, window_start=created, window_end=now)
    snapshot = GitHubSnapshot(
        username=settings.username,
        account_created=created,
        retrieved_at=now,
        coverage=coverage,
    )
    repositories: dict[str, Repository] = {}
    calendar = {}

    for start, end in year_windows(created, now):
        log.info("Collecting contributions %s to %s", start.date(), end.date())
        year = api.contributions(start, end)
        for day in year.calendar:
            calendar[day.date] = day
        for repo in year.repositories:
            repositories.setdefault(repo.name_with_owner, repo)
        if year.restricted:
            snapshot.restricted_contributions[start.year] = year.restricted

        for pr, repo in api.pull_requests(start, end):
            repositories.setdefault(repo.name_with_owner, repo)
            snapshot.pull_requests.append(pr)
        for review, repo in api.reviews(start, end):
            repositories.setdefault(repo.name_with_owner, repo)
            snapshot.reviews.append(review)

    snapshot.calendar = [calendar[d] for d in sorted(calendar)]
    snapshot.repositories = dict(sorted(repositories.items()))
    if snapshot.restricted_contributions:
        coverage.note(
            "Some contributions were to private repositories this token cannot read; "
            "they count towards totals but not languages or habits."
        )

    _collect_commits(api, settings, snapshot, created, window)
    _collect_pull_request_details(api, settings, snapshot, window)

    coverage.add("repositories", len(snapshot.repositories))
    coverage.add("commits", len(snapshot.commits))
    coverage.add("pull_requests", len(snapshot.pull_requests))
    coverage.add("reviews", len(snapshot.reviews))
    coverage.add("cache_hits", api.cache.hits)
    coverage.complete = not coverage.counts.get("inaccessible_repositories")
    return snapshot


def _collect_commits(
    api: GitHubApi,
    settings: Settings,
    snapshot: GitHubSnapshot,
    since: datetime,
    window: DetailWindow | None,
) -> None:
    coverage = snapshot.coverage
    for index, name in enumerate(snapshot.repositories, start=1):
        log.info("Reading commits from repository %d of %d", index, len(snapshot.repositories))
        try:
            commits = api.commits(name, since)
        except ApiError as error:
            if isinstance(error, RateLimitError) or error.status not in INACCESSIBLE:
                raise
            coverage.add("inaccessible_repositories")
            coverage.note("Some repositories could not be read; their commits are unclassified.")
            continue
        for commit in commits:
            if commit.parents > 1:
                continue  # merge commits repeat changes made elsewhere
            wanted = window is None or window.needs_files(commit.authored_at)
            if wanted and not settings.is_excluded(name):
                try:
                    commit.files, commit.truncated = api.commit_files(name, commit.sha)
                except ApiError as error:
                    if isinstance(error, RateLimitError) or error.status not in INACCESSIBLE:
                        raise
                    coverage.add("inaccessible_commits")
            snapshot.commits.append(commit)


def _collect_pull_request_details(
    api: GitHubApi,
    settings: Settings,
    snapshot: GitHubSnapshot,
    window: DetailWindow | None,
) -> None:
    for pr in snapshot.pull_requests:
        if not pr.merged_at or settings.is_excluded(pr.repo):
            continue
        try:
            if window is None or window.needs_pr_commits(pr.merged_at):
                pr.commits = api.pull_request_commits(pr)
            if window is None or window.needs_files(pr.merged_at):
                pr.files, pr.truncated = api.pull_request_files(pr)
        except ApiError as error:
            if isinstance(error, RateLimitError) or error.status not in INACCESSIBLE:
                raise
            snapshot.coverage.add("inaccessible_pull_requests")


def collect_from_api(
    settings: Settings,
    now: datetime | None = None,
    window: DetailWindow | None = None,
) -> GitHubSnapshot:
    if not settings.token:
        raise SystemExit("GITHUB_TOKEN is required to collect from the GitHub API.")
    cache = ResponseCache(settings.cache_dir)
    with ApiClient(settings.api_url, settings.token) as client:
        return collect(GitHubApi(client, settings.username, cache), settings, now, window)


def load_snapshot(path: Path) -> GitHubSnapshot:
    return GitHubSnapshot.model_validate_json(path.read_text(encoding="utf-8"))
