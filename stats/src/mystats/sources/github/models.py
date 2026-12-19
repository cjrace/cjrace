"""Validated GitHub records.

These records contain repository names and file paths. They are internal to a
run and must never be written to a public output; the processing layer turns
them into anonymous aggregates.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from mystats.core.models import Coverage

OwnerType = Literal["own", "org", "external"]


class Repository(BaseModel):
    name_with_owner: str
    owner_type: OwnerType
    is_private: bool = False
    is_fork: bool = False
    is_archived: bool = False


class FileChange(BaseModel):
    filename: str
    additions: int = 0
    deletions: int = 0


class Commit(BaseModel):
    repo: str
    sha: str
    authored_at: datetime
    parents: int = 1
    # None means the file list could not be retrieved.
    files: list[FileChange] | None = None
    truncated: bool = False


class PullRequestCommit(BaseModel):
    sha: str
    authored_at: datetime | None = None
    author_login: str | None = None


class PullRequest(BaseModel):
    repo: str
    number: int
    created_at: datetime
    merged_at: datetime | None = None
    merge_commit_sha: str | None = None
    commits: list[PullRequestCommit] | None = None
    files: list[FileChange] | None = None
    truncated: bool = False


class Review(BaseModel):
    repo: str
    pr_number: int
    submitted_at: datetime


class CalendarDay(BaseModel):
    date: date
    count: int


class GitHubSnapshot(BaseModel):
    """Everything collected in one run."""

    username: str
    account_created: datetime
    retrieved_at: datetime
    calendar: list[CalendarDay] = Field(default_factory=list)
    repositories: dict[str, Repository] = Field(default_factory=dict)
    commits: list[Commit] = Field(default_factory=list)
    pull_requests: list[PullRequest] = Field(default_factory=list)
    reviews: list[Review] = Field(default_factory=list)
    # Contributions to private repositories the token cannot see, by year.
    restricted_contributions: dict[int, int] = Field(default_factory=dict)
    coverage: Coverage
