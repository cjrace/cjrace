"""Turn a GitHub snapshot into anonymous aggregates and card-ready statistics."""

from __future__ import annotations

import calendar as cal
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from mystats.config import TIMEZONE, TOP_LANGUAGES, USERNAME, is_excluded
from mystats.history import (
    BusiestDay,
    CoverageSummary,
    History,
    MonthStats,
    RepoCounts,
    Streak,
    YearStats,
    is_current,
    merge,
)
from mystats.languages import classify, language_color
from mystats.models import DetailWindow, FileChange, PullRequest, Snapshot

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# Attribution ---------------------------------------------------------------


@dataclass(frozen=True)
class Unit:
    """One attributable piece of work: a merged pull request or a direct commit."""

    repo: str
    when: datetime
    files: list[FileChange] | None
    excluded: bool


def contribution_units(snapshot: Snapshot) -> list[Unit]:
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

    units = [Unit(pr.repo, pr.merged_at, pr.files, is_excluded(pr.repo)) for pr in merged]
    for commit in snapshot.commits:
        if (commit.repo, commit.sha) in pr_shas or (
            commit.repo,
            commit.authored_at,
        ) in pr_author_times:
            continue
        units.append(Unit(commit.repo, commit.authored_at, commit.files, is_excluded(commit.repo)))
    return units


def _squash_is_counted_elsewhere(pr: PullRequest) -> bool:
    """Whether a merged pull request's merge or squash commit would be a second count.

    A run does not read the commits of older pull requests. Their squash commits are
    still left out, or later runs would add back what a full read had removed.
    Excluded repositories never have their pull request commits read, so keep theirs.
    """
    if pr.commits is None:
        return not is_excluded(pr.repo)
    return any(c.authored_at and (c.author_login or "").lower() == USERNAME for c in pr.commits)


def authored_commit_times(snapshot: Snapshot) -> list[tuple[str, datetime]]:
    """Distinct commits authored by the user, as (repo, author time)."""
    seen_shas: set[str] = set()
    seen_times: set[tuple[str, datetime]] = set()
    result = []
    squashes = {
        (pr.repo, pr.merge_commit_sha)
        for pr in snapshot.pull_requests
        if pr.merged_at and _squash_is_counted_elsewhere(pr)
    }

    def add(repo: str, sha: str, when: datetime) -> None:
        if sha in seen_shas or (repo, when) in seen_times:
            return
        seen_shas.add(sha)
        seen_times.add((repo, when))
        result.append((repo, when))

    for commit in snapshot.commits:
        if (commit.repo, commit.sha) not in squashes:
            add(commit.repo, commit.sha, commit.authored_at)
    for pr in snapshot.pull_requests:
        for commit in pr.commits or []:
            if commit.authored_at and (commit.author_login or "").lower() == USERNAME:
                add(pr.repo, commit.sha, commit.authored_at)
    return result


# History -------------------------------------------------------------------


def longest_streak(days: dict[date, int]) -> Streak | None:
    best: Streak | None = None
    start = previous = None
    for day in sorted(day for day, count in days.items() if count):
        if previous is None or day - previous != timedelta(days=1):
            start = day
        length = (day - start).days + 1
        if best is None or length > best.days:
            best = Streak(days=length, start=start, end=day)
        previous = day
    return best


def busiest_day(days: dict[date, int]) -> BusiestDay | None:
    """The earliest day with the most contributions."""
    if not any(days.values()):
        return None
    best = max(sorted(days), key=lambda day: days[day])
    return BusiestDay(date=best, contributions=days[best])


def _local(value: datetime) -> datetime:
    return value.astimezone(TIMEZONE)


def _month_key(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def first_recent_month(as_of: date) -> str:
    """First month of the "last 12 months" window: this month and the 11 before it."""
    return _month_key(date(as_of.year - (1 if as_of.month < 12 else 0), as_of.month % 12 + 1, 1))


def detail_window(previous: History | None) -> DetailWindow:
    """How far back a run must read detail; everything if there is no usable history.

    Lines for finished months are never recalculated, so older files are not
    needed. Commits inside pull requests are needed for the last 12 months, and for
    the whole of the year that starts in, so that work merged after a month or year
    has ended is still added to it.
    """
    if previous is None or not is_current(previous):
        return DetailWindow()
    updated = previous.updated
    first_year = int(first_recent_month(updated)[:4])
    return DetailWindow(
        files_since=datetime(updated.year, updated.month, 1, tzinfo=TIMEZONE),
        pr_commits_since=datetime(first_year, 1, 1, tzinfo=TIMEZONE),
    )


def build_history(snapshot: Snapshot, previous: History | None = None) -> History:
    """Monthly and yearly totals, keeping finished periods from ``previous``."""
    today = _local(snapshot.retrieved_at).date()
    created = _local(snapshot.account_created).date()
    months: dict[str, MonthStats] = defaultdict(MonthStats)
    years: dict[str, YearStats] = defaultdict(YearStats)
    month_repos: dict[str, set[str]] = defaultdict(set)
    year_repos: dict[str, set[str]] = defaultdict(set)
    all_repos: set[str] = set()
    recent_repos: set[str] = set()
    first_recent = first_recent_month(today)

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

    days = {day: count for day, count in snapshot.calendar.items() if created <= day <= today}
    for day, count in days.items():
        stats = months[_month_key(day)]
        stats.contributions += count
        stats.days_covered += 1

    for repo, when in authored_commit_times(snapshot):
        local = _local(when)
        months[_month_key(local)].commits += 1
        touch(repo, local)
        slot(local)

    for pr in snapshot.pull_requests:
        local = _local(pr.created_at)
        stats = months[_month_key(local)]
        stats.prs_opened += 1
        if snapshot.repositories[pr.repo] != "own":
            stats.collaborative += 1
        touch(pr.repo, local)
        slot(local)
        if pr.merged_at:
            months[_month_key(_local(pr.merged_at))].prs_merged += 1

    for review in snapshot.reviews:
        local = _local(review.submitted_at)
        stats = months[_month_key(local)]
        stats.reviews += 1
        if snapshot.repositories[review.repo] != "own":
            stats.collaborative += 1
        touch(review.repo, local)
        slot(local)

    for unit in contribution_units(snapshot):
        stats = months[_month_key(_local(unit.when))]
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
        tally = Counter(snapshot.repositories[r] for r in repos)
        return RepoCounts(own=tally["own"], org=tally["org"], external=tally["external"])

    for key, repos in month_repos.items():
        months[key].repos_contributed = counts(repos)
    for key, repos in year_repos.items():
        years[key].repos_contributed = counts(repos)

    for stats in months.values():
        stats.lines_changed = dict(sorted(stats.lines_changed.items()))
    for stats in years.values():
        stats.weekday_hour = dict(sorted(stats.weekday_hour.items()))

    fresh = History(
        updated=today,
        account_created=created,
        repos_contributed_all_time=counts(all_repos),
        repos_contributed_last_12_months=counts(recent_repos),
        longest_streak=longest_streak(days),
        busiest_day=busiest_day(days),
        months=dict(sorted(months.items())),
        years=dict(sorted(years.items())),
    )
    history = merge(previous, fresh)
    history.coverage = coverage_summary(history, snapshot.notes)
    return history


def coverage_summary(history: History, notes: list[str]) -> CoverageSummary:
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
        notes=notes,
    )


# Card statistics -----------------------------------------------------------


@dataclass
class Totals:
    contributions: int
    commits: int
    prs_opened: int
    prs_merged: int
    reviews: int


@dataclass
class LanguageShare:
    name: str
    share: float
    color: str


@dataclass
class Record:
    label: str
    value: str
    detail: str


@dataclass
class PublicSummary:
    """Everything the cards show. Contains no repository names or paths."""

    as_of: date
    since: date
    all_time: Totals
    last_year: Totals
    repos_contributed: int
    repos_contributed_last_year: int
    languages: list[LanguageShare]
    classified_share: float
    lines_excluded_share: float
    weekday_totals: list[int]
    hour_totals: list[int]
    heatmap: list[list[int]]
    timed_events: int
    first_timed_month: str | None
    top_weekday: str | None
    top_hour: int | None
    top_slot: tuple[str, int, int] | None
    records: list[Record]


def _totals(months: list[MonthStats]) -> Totals:
    return Totals(
        contributions=sum(m.contributions for m in months),
        commits=sum(m.commits for m in months),
        prs_opened=sum(m.prs_opened for m in months),
        prs_merged=sum(m.prs_merged for m in months),
        reviews=sum(m.reviews for m in months),
    )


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


def summarise(history: History) -> PublicSummary:
    as_of = history.updated
    months = history.months
    first_recent = first_recent_month(as_of)
    recent = [m for key, m in months.items() if key >= first_recent]

    lines: Counter[str] = Counter()
    for stats in months.values():
        lines.update(stats.lines_changed)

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
    streak = history.longest_streak
    if streak:
        records.append(
            Record(
                label="Longest streak",
                value=f"{streak.days} days",
                detail=f"{streak.start:%d %b %Y} to {streak.end:%d %b %Y}",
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
    busiest = history.busiest_day
    if busiest:
        records.append(
            Record(
                label="Busiest single day",
                value=f"{busiest.date:%d %b %Y}",
                detail=f"{busiest.contributions:,} contributions",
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
        as_of=as_of,
        since=history.account_created,
        all_time=_totals(list(months.values())),
        last_year=_totals(recent),
        repos_contributed=history.repos_contributed_all_time.total,
        repos_contributed_last_year=history.repos_contributed_last_12_months.total,
        languages=language_shares(dict(lines), TOP_LANGUAGES),
        classified_share=history.coverage.classified_share,
        lines_excluded_share=history.coverage.lines_excluded_share,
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
