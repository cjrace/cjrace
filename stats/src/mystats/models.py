"""What is collected from GitHub in one run.

These records hold repository names and file paths, so they must never be
written to a public file. ``stats.py`` turns them into anonymous totals.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, Field

OwnerType = Literal["own", "org", "external"]
BEGINNING = datetime.min.replace(tzinfo=UTC)


class FileChange(BaseModel):
    filename: str
    additions: int = 0
    deletions: int = 0


class Commit(BaseModel):
    repo: str
    sha: str
    authored_at: datetime
    # None means the files were not read, or could not be.
    files: list[FileChange] | None = None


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


class Review(BaseModel):
    repo: str
    submitted_at: datetime


class Snapshot(BaseModel):
    account_created: datetime
    retrieved_at: datetime
    calendar: dict[date, int] = Field(default_factory=dict)
    repositories: dict[str, OwnerType] = Field(default_factory=dict)
    commits: list[Commit] = Field(default_factory=list)
    pull_requests: list[PullRequest] = Field(default_factory=list)
    reviews: list[Review] = Field(default_factory=list)
    # Private contributions GitHub counts but that could not be found, by year.
    restricted_contributions: dict[int, int] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class DetailWindow:
    """How far back to read detail. Older work is still listed and counted."""

    files_since: datetime = BEGINNING
    pr_commits_since: datetime = BEGINNING
