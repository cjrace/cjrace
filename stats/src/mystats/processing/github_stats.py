"""Turn a GitHub snapshot into anonymous aggregates and card-ready statistics."""

from __future__ import annotations

import calendar as cal
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from mystats.core.config import Settings
from mystats.processing.history import (
    CoverageSummary,
    History,
    MonthStats,
    RepoCounts,
    YearStats,
    is_current,
)
from mystats.sources.github.collect import DetailWindow
from mystats.sources.github.languages import classify, language_color
from mystats.sources.github.models import FileChange, GitHubSnapshot

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# Attribution ---------------------------------------------------------------


@dataclass(frozen=True)
class Unit:
    """One attributable piece of work: a merged pull request or a direct commit."""

    repo: str
    when: datetime
    files: list[FileChange] | None
    excluded: bool


def contribution_units(snapshot: GitHubSnapshot, settings: Settings) -> list[Unit]:
    """Merged PRs authored by the user, plus direct commits not already in one.

    A direct commit is a duplicate of a merged PR when its SHA is one of the PR's
    commits or its merge/squash commit, or when it has the same author timestamp
    as one of the PR's commits (a rebase merge rewrites SHAs but keeps author
    dates).
    """
    merged = [pr for pr in snapshot.pull_requests if pr.merged_at]
    pr_shas: set[tuple[str, str]] = set()
    pr_author_times: set[tuple[str, datetime]] = set()
    for pr in merged:
        if pr.merge_commit_sha:
            pr_shas.add((pr.repo, pr.merge_commit_sha))
        for commit in pr.commits or []:
            pr_shas.add((pr.repo, commit.sha))
            if commit.authored_at:
                pr_author_times.add((pr.repo, commit.authored_at))

    units = [Unit(pr.repo, pr.merged_at, pr.files, settings.is_excluded(pr.repo)) for pr in merged]
    for commit in snapshot.commits:
        if (commit.repo, commit.sha) in pr_shas or (
            commit.repo,
            commit.authored_at,
        ) in pr_author_times:
            continue
        units.append(
            Unit(commit.repo, commit.authored_at, commit.files, settings.is_excluded(commit.repo))
        )
    return units


def authored_commit_times(snapshot: GitHubSnapshot) -> list[tuple[str, datetime]]:
    """Distinct commits authored by the user, as (repo, author time)."""
    seen_shas: set[str] = set()
    seen_times: set[tuple[str, datetime]] = set()
    result = []

    def add(repo: str, sha: str, when: datetime) -> None:
        if sha in seen_shas or (repo, when) in seen_times:
            return
        seen_shas.add(sha)
        seen_times.add((repo, when))
        result.append((repo, when))

    for commit in snapshot.commits:
        add(commit.repo, commit.sha, commit.authored_at)
    login = snapshot.username.lower()
    for pr in snapshot.pull_requests:
        for commit in pr.commits or []:
            if commit.authored_at and (commit.author_login or "").lower() == login:
                add(pr.repo, commit.sha, commit.authored_at)
    return result


# History -------------------------------------------------------------------


def _local(value: datetime, tz: ZoneInfo) -> datetime:
    return value.astimezone(tz)


def _month_key(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def first_recent_month(as_of: date) -> str:
    """First month of the "last 12 months" window: this month and the 11 before it."""
    return _month_key(date(as_of.year - (1 if as_of.month < 12 else 0), as_of.month % 12 + 1, 1))


def detail_window(previous: History | None, settings: Settings) -> DetailWindow | None:
    """How far back a run must read detail, or None to read everything.

    Months that ended before the stored history was written are never rewritten,
    so their changed files are not needed. The habits and repository figures for
    the current year and the last 12 months are recalculated, so commits inside
    pull requests are needed that far back.
    """
    if previous is None or not is_current(previous):
        return None
    tz = ZoneInfo(settings.timezone)
    updated = previous.updated
    month_start = datetime(updated.year, updated.month, 1, tzinfo=tz)
    year, month = (int(part) for part in first_recent_month(updated).split("-"))
    recent_start = datetime(year, month, 1, tzinfo=tz)
    year_start = datetime(updated.year, 1, 1, tzinfo=tz)
    return DetailWindow(files_since=month_start, pr_commits_since=min(year_start, recent_start))


def build_history(snapshot: GitHubSnapshot, settings: Settings) -> History:
    tz = ZoneInfo(settings.timezone)
    today = _local(snapshot.retrieved_at, tz).date()
    created = _local(snapshot.account_created, tz).date()
    months: dict[str, MonthStats] = defaultdict(MonthStats)
    years: dict[str, YearStats] = defaultdict(YearStats)
    month_repos: dict[str, set[str]] = defaultdict(set)
    year_repos: dict[str, set[str]] = defaultdict(set)
    all_repos: set[str] = set()
    recent_repos: set[str] = set()
    first_recent = first_recent_month(today)

    def owner_type(repo: str) -> str:
        info = snapshot.repositories.get(repo)
        return info.owner_type if info else "external"

    def touch(repo: str, local: datetime) -> None:
        month_repos[_month_key(local)].add(repo)
        year_repos[str(local.year)].add(repo)
        all_repos.add(repo)
        if _month_key(local) >= first_recent:
            recent_repos.add(repo)

    def slot(local: datetime) -> None:
        key = f"{WEEKDAYS[local.weekday()]}-{local.hour:02d}"
        hours = years[str(local.year)].weekday_hour
        hours[key] = hours.get(key, 0) + 1

    for day in snapshot.calendar:
        if created <= day.date <= today:
            stats = months[_month_key(day.date)]
            stats.contributions += day.count
            stats.days_covered += 1

    for repo, when in authored_commit_times(snapshot):
        local = _local(when, tz)
        months[_month_key(local)].commits += 1
        touch(repo, local)
        slot(local)

    for pr in snapshot.pull_requests:
        local = _local(pr.created_at, tz)
        stats = months[_month_key(local)]
        stats.prs_opened += 1
        if owner_type(pr.repo) != "own":
            stats.collaborative += 1
        touch(pr.repo, local)
        slot(local)
        if pr.merged_at:
            months[_month_key(_local(pr.merged_at, tz))].prs_merged += 1

    for review in snapshot.reviews:
        local = _local(review.submitted_at, tz)
        stats = months[_month_key(local)]
        stats.reviews += 1
        if owner_type(review.repo) != "own":
            stats.collaborative += 1
        touch(review.repo, local)
        slot(local)

    for unit in contribution_units(snapshot, settings):
        stats = months[_month_key(_local(unit.when, tz))]
        if unit.excluded:
            stats.units_excluded += 1
            continue
        if unit.files is None:
            stats.units_unclassified += 1
            continue
        stats.units_classified += 1
        for change in unit.files:
            lines = change.additions + change.deletions
            result = classify(change.filename, lines)
            if result.language:
                stats.lines_changed[result.language] = (
                    stats.lines_changed.get(result.language, 0) + lines
                )
            else:
                stats.lines_excluded += lines

    for year, count in snapshot.restricted_contributions.items():
        years[str(year)].restricted_contributions = count

    def counts(repos: set[str]) -> RepoCounts:
        tally = Counter(owner_type(r) for r in repos)
        return RepoCounts(own=tally["own"], org=tally["org"], external=tally["external"])

    for key, repos in month_repos.items():
        months[key].repos_contributed = counts(repos)
    for key, repos in year_repos.items():
        years[key].repos_contributed = counts(repos)

    for stats in months.values():
        stats.lines_changed = dict(sorted(stats.lines_changed.items()))
    for stats in years.values():
        stats.weekday_hour = dict(sorted(stats.weekday_hour.items()))

    history = History(
        updated=today,
        account_created=created,
        repos_contributed_all_time=counts(all_repos),
        repos_contributed_last_12_months=counts(recent_repos),
        months=dict(sorted(months.items())),
        years=dict(sorted(years.items())),
    )
    history.coverage = coverage_summary(history, snapshot.coverage.notes)
    return history


def coverage_summary(history: History, notes: list[str] | None = None) -> CoverageSummary:
    classified = sum(m.units_classified for m in history.months.values())
    unclassified = sum(m.units_unclassified for m in history.months.values())
    restricted = sum(y.restricted_contributions for y in history.years.values())
    total_units = classified + unclassified + restricted
    counted = sum(sum(m.lines_changed.values()) for m in history.months.values())
    excluded = sum(m.lines_excluded for m in history.months.values())
    return CoverageSummary(
        classified_share=round(classified / total_units, 4) if total_units else 0.0,
        unclassified_share=round((unclassified + restricted) / total_units, 4)
        if total_units
        else 0.0,
        lines_excluded_share=round(excluded / (counted + excluded), 4)
        if counted + excluded
        else 0.0,
        notes=list(notes or []),
    )


# Card statistics -----------------------------------------------------------


class Totals(BaseModel):
    contributions: int = 0
    commits: int = 0
    prs_opened: int = 0
    prs_merged: int = 0
    reviews: int = 0


class LanguageShare(BaseModel):
    name: str
    share: float
    color: str


class Record(BaseModel):
    label: str
    value: str
    detail: str = ""


class PublicSummary(BaseModel):
    """Everything the cards show. Contains no repository names or paths."""

    display_name: str
    as_of: date
    since: date
    all_time: Totals
    last_year: Totals
    repos_contributed: int
    repos_contributed_last_year: int
    languages: list[LanguageShare]
    classified_share: float
    unclassified_share: float
    lines_excluded_share: float = 0.0
    top_language_by_year: dict[str, str]
    weekday_totals: list[int]
    hour_totals: list[int]
    heatmap: list[list[int]]
    timed_events: int
    first_timed_month: str | None = None
    top_weekday: str | None
    top_hour: int | None
    top_slot: tuple[str, int, int] | None
    records: list[Record] = Field(default_factory=list)


def _totals(months: list[MonthStats]) -> Totals:
    return Totals(
        contributions=sum(m.contributions for m in months),
        commits=sum(m.commits for m in months),
        prs_opened=sum(m.prs_opened for m in months),
        prs_merged=sum(m.prs_merged for m in months),
        reviews=sum(m.reviews for m in months),
    )


def longest_streak(days: dict[date, int]) -> tuple[int, date | None, date | None]:
    best = (0, None, None)
    run_start: date | None = None
    previous: date | None = None
    for day in sorted(d for d, count in days.items() if count > 0):
        if previous is None or day - previous != timedelta(days=1):
            run_start = day
        length = (day - run_start).days + 1
        if length > best[0]:
            best = (length, run_start, day)
        previous = day
    return best


def favourite_month(history: History) -> tuple[int, float] | None:
    """Calendar month with the highest mean daily contributions.

    Each year's month is first normalised to contributions per observed day, so
    month length and part-covered months (account creation, the current month)
    do not bias the result. The per-year rates are then averaged.
    """
    rates: dict[int, list[float]] = defaultdict(list)
    for key, stats in history.months.items():
        if stats.days_covered:
            rates[int(key[5:7])].append(stats.contributions / stats.days_covered)
    if not rates:
        return None
    means = {month: sum(values) / len(values) for month, values in rates.items()}
    month = max(sorted(means), key=lambda m: means[m])
    return month, means[month]


def _month_label(key: str) -> str:
    return f"{cal.month_abbr[int(key[5:7])]} {key[:4]}"


def language_shares(lines: dict[str, int], top: int) -> list[LanguageShare]:
    total = sum(lines.values())
    if not total:
        return []
    ranked = sorted(lines.items(), key=lambda item: (-item[1], item[0]))
    shares = [
        LanguageShare(name=name, share=round(count / total, 4), color=language_color(name))
        for name, count in ranked[:top]
    ]
    rest = sum(count for _, count in ranked[top:])
    if rest:
        shares.append(LanguageShare(name="Other", share=round(rest / total, 4), color="#4c566a"))
    return shares


def summarise(
    history: History, snapshot: GitHubSnapshot | None, settings: Settings
) -> PublicSummary:
    as_of = history.updated
    months = history.months
    first_recent = first_recent_month(as_of)
    recent = [m for key, m in months.items() if key >= first_recent]

    lines: Counter[str] = Counter()
    by_year: dict[str, Counter[str]] = defaultdict(Counter)
    for key, stats in months.items():
        lines.update(stats.lines_changed)
        by_year[key[:4]].update(stats.lines_changed)
    top_language_by_year = {
        year: max(sorted(counter), key=lambda name: counter[name])
        for year, counter in sorted(by_year.items())
        if counter
    }

    heatmap = [[0] * 24 for _ in WEEKDAYS]
    for stats in history.years.values():
        for key, count in stats.weekday_hour.items():
            weekday, hour = key.split("-")
            heatmap[WEEKDAYS.index(weekday)][int(hour)] += count
    weekday_totals = [sum(row) for row in heatmap]
    hour_totals = [sum(row[h] for row in heatmap) for h in range(24)]
    timed = sum(weekday_totals)
    first_timed = next(
        (k for k, m in sorted(months.items()) if m.commits + m.prs_opened + m.reviews > 0), None
    )
    top_slot = None
    if timed:
        count, neg_day, neg_hour = max((heatmap[d][h], -d, -h) for d in range(7) for h in range(24))
        top_slot = (WEEKDAYS[-neg_day], -neg_hour, count)

    records: list[Record] = []
    if snapshot is not None:
        days = {d.date: d.count for d in snapshot.calendar}
        length, start, end = longest_streak(days)
        if length:
            records.append(
                Record(
                    label="Longest streak",
                    value=f"{length} days",
                    detail=f"{start:%d %b %Y} to {end:%d %b %Y}",
                )
            )
    if months:
        key = max(sorted(months), key=lambda k: months[k].contributions)
        records.append(
            Record(
                label="Busiest month",
                value=_month_label(key),
                detail=f"{months[key].contributions:,} contributions",
            )
        )
    if snapshot is not None and any(d.count for d in snapshot.calendar):
        best = max(sorted(snapshot.calendar, key=lambda d: d.date), key=lambda d: d.count)
        records.append(
            Record(
                label="Busiest single day",
                value=f"{best.date:%d %b %Y}",
                detail=f"{best.count:,} contributions",
            )
        )
    favourite = favourite_month(history)
    if favourite:
        records.append(
            Record(
                label="Favourite month",
                value=cal.month_name[favourite[0]],
                detail=f"{favourite[1]:.1f} contributions a day",
            )
        )
    yearly: dict[str, list[MonthStats]] = defaultdict(list)
    for key, stats in months.items():
        yearly[key[:4]].append(stats)
    if yearly:
        collab = {y: sum(m.collaborative for m in ms) for y, ms in yearly.items()}
        year = max(sorted(collab), key=lambda y: collab[y])
        if collab[year]:
            records.append(
                Record(
                    label="Most collaborative year",
                    value=year,
                    detail=f"{collab[year]:,} PRs and reviews for others",
                )
            )
        active = {y: sum(m.contributions for m in ms) for y, ms in yearly.items()}
        year = max(sorted(active), key=lambda y: active[y])
        records.append(
            Record(
                label="Most active year",
                value=year,
                detail=f"{active[year]:,} contributions",
            )
        )

    return PublicSummary(
        display_name=settings.display_name,
        as_of=as_of,
        since=history.account_created,
        all_time=_totals(list(months.values())),
        last_year=_totals(recent),
        repos_contributed=history.repos_contributed_all_time.total,
        repos_contributed_last_year=history.repos_contributed_last_12_months.total,
        languages=language_shares(dict(lines), settings.top_languages),
        classified_share=history.coverage.classified_share,
        unclassified_share=history.coverage.unclassified_share,
        lines_excluded_share=history.coverage.lines_excluded_share,
        top_language_by_year=top_language_by_year,
        weekday_totals=weekday_totals,
        hour_totals=hour_totals,
        heatmap=heatmap,
        timed_events=timed,
        first_timed_month=first_timed,
        top_weekday=WEEKDAYS[weekday_totals.index(max(weekday_totals))] if timed else None,
        top_hour=hour_totals.index(max(hour_totals)) if timed else None,
        top_slot=top_slot,
        records=records,
    )
