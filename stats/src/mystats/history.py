"""The permanent, public-safe history file.

The file holds monthly and yearly aggregates, plus the longest streak and busiest
day: no repository names, file paths or other daily data. Counts can rise, as work
on a branch only becomes visible when its pull request merges, but they never fall.
That way they survive losing access to a repository, or a run with a token that can
read less than the last one.
"""

from __future__ import annotations

import calendar
import json
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

SCHEMA_VERSION = 1
# Bump when the attribution method changes; the history is then rebuilt.
METHODOLOGY_VERSION = 3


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


class Streak(BaseModel):
    days: int
    start: date
    end: date


class BusiestDay(BaseModel):
    date: date
    contributions: int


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
    longest_streak: Streak | None = None
    busiest_day: BusiestDay | None = None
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


def _highest(old: RepoCounts, new: RepoCounts) -> RepoCounts:
    return RepoCounts(
        own=max(old.own, new.own),
        org=max(old.org, new.org),
        external=max(old.external, new.external),
    )


def _merge_month(old: MonthStats, new: MonthStats, finished: bool) -> MonthStats:
    """The higher of each count. Lines for a finished month stay as stored, as its
    files are not re-read; otherwise they come from the new run.
    """
    counts = (
        "contributions",
        "days_covered",
        "commits",
        "prs_opened",
        "prs_merged",
        "reviews",
        "collaborative",
    )
    update = {name: max(getattr(old, name), getattr(new, name)) for name in counts}
    update["repos_contributed"] = _highest(old.repos_contributed, new.repos_contributed)
    return (old if finished else new).model_copy(update=update)


def _merge_year(old: YearStats, new: YearStats, finished: bool) -> YearStats:
    slots = sorted(old.weekday_hour.keys() | new.weekday_hour.keys())
    return YearStats(
        weekday_hour={
            slot: max(old.weekday_hour.get(slot, 0), new.weekday_hour.get(slot, 0))
            for slot in slots
        },
        # Losing access after the year ends does not undo what was already found.
        restricted_contributions=(old if finished else new).restricted_contributions,
        repos_contributed=_highest(old.repos_contributed, new.repos_contributed),
    )


def merge(existing: History | None, fresh: History) -> History:
    """Combine a stored history with freshly calculated figures.

    Counts keep the higher of the two. A period is finished if it ended before the
    stored file was last updated. A change of schema or methodology version replaces
    the stored history entirely.
    """
    if existing is None or not is_current(existing):
        return fresh

    months = dict(fresh.months)
    for key, stats in existing.months.items():
        finished = month_end(key) < existing.updated
        months[key] = _merge_month(stats, months.get(key, MonthStats()), finished)
    years = dict(fresh.years)
    for key, stats in existing.years.items():
        finished = year_end(key) < existing.updated
        years[key] = _merge_year(stats, years.get(key, YearStats()), finished)

    streaks = [s for s in (existing.longest_streak, fresh.longest_streak) if s]
    busiest = [d for d in (existing.busiest_day, fresh.busiest_day) if d]
    return fresh.model_copy(
        update={
            "account_created": min(existing.account_created, fresh.account_created),
            "repos_contributed_all_time": _highest(
                existing.repos_contributed_all_time, fresh.repos_contributed_all_time
            ),
            "longest_streak": max(streaks, key=lambda s: s.days, default=None),
            "busiest_day": max(busiest, key=lambda d: d.contributions, default=None),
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
