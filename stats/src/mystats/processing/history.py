"""The permanent, public-safe history file.

The file holds monthly and yearly aggregates only: no repository names, file
paths or daily data. Periods that had already ended when the file was last
written are never rewritten, so detail survives losing access to a repository.
"""

from __future__ import annotations

import calendar
import json
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

SCHEMA_VERSION = 1
# Bump when the attribution method changes; the history is then rebuilt.
METHODOLOGY_VERSION = 1


class RepoCounts(BaseModel):
    own: int = 0
    org: int = 0
    external: int = 0

    @property
    def total(self) -> int:
        return self.own + self.org + self.external


class MonthStats(BaseModel):
    contributions: int = 0
    days_covered: int = 0
    commits: int = 0
    prs_opened: int = 0
    prs_merged: int = 0
    reviews: int = 0
    collaborative: int = 0
    repos_contributed: RepoCounts = Field(default_factory=RepoCounts)
    lines_changed: dict[str, int] = Field(default_factory=dict)
    lines_excluded: int = 0
    units_classified: int = 0
    units_unclassified: int = 0
    units_excluded: int = 0


class YearStats(BaseModel):
    weekday_hour: dict[str, int] = Field(default_factory=dict)
    restricted_contributions: int = 0
    repos_contributed: RepoCounts = Field(default_factory=RepoCounts)


class CoverageSummary(BaseModel):
    classified_share: float = 0.0
    unclassified_share: float = 0.0
    lines_excluded_share: float = 0.0
    notes: list[str] = Field(default_factory=list)


class History(BaseModel):
    schema_version: int = SCHEMA_VERSION
    methodology_version: int = METHODOLOGY_VERSION
    updated: date
    account_created: date
    coverage: CoverageSummary = Field(default_factory=CoverageSummary)
    repos_contributed_all_time: RepoCounts = Field(default_factory=RepoCounts)
    repos_contributed_last_12_months: RepoCounts = Field(default_factory=RepoCounts)
    months: dict[str, MonthStats] = Field(default_factory=dict)
    years: dict[str, YearStats] = Field(default_factory=dict)


def month_end(key: str) -> date:
    year, month = (int(part) for part in key.split("-"))
    return date(year, month, calendar.monthrange(year, month)[1])


def year_end(key: str) -> date:
    return date(int(key), 12, 31)


def is_current(history: History) -> bool:
    """Whether a stored history was built by this schema and method."""
    return (history.schema_version, history.methodology_version) == (
        SCHEMA_VERSION,
        METHODOLOGY_VERSION,
    )


def merge(existing: History | None, fresh: History) -> History:
    """Combine a stored history with freshly calculated figures.

    Periods that ended before the stored file was last updated are final and are
    kept as stored. Everything else comes from the fresh calculation. A change of
    schema or methodology version replaces the stored history entirely.
    """
    if (
        existing is None
        or existing.schema_version != fresh.schema_version
        or existing.methodology_version != fresh.methodology_version
    ):
        return fresh

    months = dict(fresh.months)
    for key, stats in existing.months.items():
        if month_end(key) < existing.updated:
            months[key] = stats
    years = dict(fresh.years)
    for key, stats in existing.years.items():
        if year_end(key) < existing.updated:
            years[key] = stats

    old, new = existing.repos_contributed_all_time, fresh.repos_contributed_all_time
    repos = RepoCounts(
        own=max(old.own, new.own),
        org=max(old.org, new.org),
        external=max(old.external, new.external),
    )
    return fresh.model_copy(
        update={
            "account_created": min(existing.account_created, fresh.account_created),
            "repos_contributed_all_time": repos,
            "months": dict(sorted(months.items())),
            "years": dict(sorted(years.items())),
        }
    )


def dumps(history: History) -> str:
    return json.dumps(history.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


def read(path: Path) -> History | None:
    if not path.exists():
        return None
    return History.model_validate_json(path.read_text(encoding="utf-8"))


def write(path: Path, history: History) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(history), encoding="utf-8", newline="\n")
