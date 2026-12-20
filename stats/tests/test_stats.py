from datetime import UTC, date, datetime

import pytest

from mystats.history import History, MonthStats, Streak
from mystats.models import (
    Commit,
    FileChange,
    PullRequest,
    PullRequestCommit,
    Review,
    Snapshot,
)
from mystats.stats import (
    authored_commit_times,
    build_history,
    contribution_units,
    favourite_month,
    longest_streak,
    summarise,
)


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


def make_snapshot(**kwargs) -> Snapshot:
    return Snapshot(
        **{
            "account_created": utc(2024, 1, 1),
            "retrieved_at": utc(2025, 6, 1),
            "repositories": {"cjrace/a": "own", "org/b": "org", EXCLUDED: "own"},
            **kwargs,
        }
    )


EXCLUDED = "cjrace/introduction-to-rap"
R_FILE = [FileChange(filename="R/x.R", additions=10, deletions=5)]
PY_FILE = [FileChange(filename="app.py", additions=3, deletions=0)]


def test_deduplicates_pull_request_and_direct_commits():
    pr = PullRequest(
        repo="org/b",
        number=1,
        created_at=utc(2024, 5, 1, 9),
        merged_at=utc(2024, 5, 2, 9),
        merge_commit_sha="squash",
        commits=[
            PullRequestCommit(sha="branch", authored_at=utc(2024, 5, 1, 8), author_login="cjrace"),
            PullRequestCommit(sha="rebased-orig", authored_at=utc(2024, 5, 1, 7)),
        ],
        files=R_FILE,
    )
    commits = [
        Commit(repo="org/b", sha="squash", authored_at=utc(2024, 5, 2, 9), files=R_FILE),
        Commit(repo="org/b", sha="branch", authored_at=utc(2024, 5, 1, 8), files=R_FILE),
        # Rebase merge: new SHA, same author time as a PR commit.
        Commit(repo="org/b", sha="rebased-new", authored_at=utc(2024, 5, 1, 7), files=R_FILE),
        Commit(repo="org/b", sha="unrelated", authored_at=utc(2024, 5, 3, 9), files=PY_FILE),
    ]
    snapshot = make_snapshot(pull_requests=[pr], commits=commits)
    units = contribution_units(snapshot)
    assert len(units) == 2
    assert sorted(u.files[0].filename for u in units) == ["R/x.R", "app.py"]

    history = build_history(snapshot)
    may = history.months["2024-05"]
    assert may.lines_changed == {"Python": 3, "R": 15}
    assert may.units_classified == 2


def test_commit_counts_do_not_double_count_rebased_commits():
    pr = PullRequest(
        repo="org/b",
        number=1,
        created_at=utc(2024, 5, 1, 9),
        merged_at=utc(2024, 5, 2, 9),
        commits=[
            PullRequestCommit(sha="orig", authored_at=utc(2024, 5, 1, 7), author_login="cjrace"),
            PullRequestCommit(sha="other", authored_at=utc(2024, 5, 1, 8), author_login="someone"),
        ],
    )
    commits = [Commit(repo="org/b", sha="rebased", authored_at=utc(2024, 5, 1, 7))]
    times = authored_commit_times(make_snapshot(pull_requests=[pr], commits=commits))
    assert times == [("org/b", utc(2024, 5, 1, 7))]


@pytest.mark.parametrize(
    ("repo", "commits", "expected"),
    [
        # My branch commit counts, and the squash commit does not.
        ("org/b", [("cjrace", 1)], [1]),
        # Commits not read on this run: still left out.
        ("org/b", None, []),
        # None of the branch commits is linked to me, so the squash commit is all there is.
        ("org/b", [(None, 1)], [2]),
        # Never read for excluded repositories.
        (EXCLUDED, None, [2]),
    ],
)
def test_commit_counts_do_not_double_count_squashed_commits(repo, commits, expected):
    pr = PullRequest(
        repo=repo,
        number=1,
        created_at=utc(2024, 5, 1, 9),
        merged_at=utc(2024, 5, 2, 9),
        merge_commit_sha="squash",
        commits=None
        if commits is None
        else [
            PullRequestCommit(sha=f"c{day}", authored_at=utc(2024, 5, day, 8), author_login=login)
            for login, day in commits
        ],
    )
    squash = Commit(repo=repo, sha="squash", authored_at=utc(2024, 5, 2, 9))
    times = authored_commit_times(make_snapshot(pull_requests=[pr], commits=[squash]))
    assert [when.day for _, when in times] == expected


def test_unreadable_and_excluded_work_is_tracked_separately():
    commits = [
        Commit(repo="org/b", sha="1", authored_at=utc(2024, 5, 1, 9), files=None),
        Commit(repo=EXCLUDED, sha="2", authored_at=utc(2024, 5, 1, 10), files=None),
        Commit(repo="org/b", sha="3", authored_at=utc(2024, 5, 1, 11), files=R_FILE),
    ]
    snapshot = make_snapshot(commits=commits, restricted_contributions={2024: 2})
    history = build_history(snapshot)
    may = history.months["2024-05"]
    assert (may.units_classified, may.units_unclassified, may.units_excluded) == (1, 1, 1)
    assert may.lines_changed == {"R": 15}
    # 1 classified out of 1 classified + 1 unreadable + 2 restricted
    assert history.coverage.classified_share == 0.25
    assert history.coverage.unclassified_share == 0.75


def test_timestamps_use_london_time_across_daylight_saving():
    commits = [
        # 31 Mar 2024: clocks go forward at 01:00 UTC.
        Commit(repo="cjrace/a", sha="a", authored_at=utc(2024, 3, 31, 0, 30)),  # 00:30 GMT
        Commit(repo="cjrace/a", sha="b", authored_at=utc(2024, 3, 31, 1, 30)),  # 02:30 BST
        # 27 Oct 2024: clocks go back at 01:00 UTC, so 01:xx happens twice.
        Commit(repo="cjrace/a", sha="c", authored_at=utc(2024, 10, 27, 0, 30)),  # 01:30 BST
        Commit(repo="cjrace/a", sha="d", authored_at=utc(2024, 10, 27, 1, 30)),  # 01:30 GMT
        # 23:30 UTC on 30 June is 00:30 on 1 July in London.
        Commit(repo="cjrace/a", sha="e", authored_at=utc(2024, 6, 30, 23, 30)),
    ]
    history = build_history(make_snapshot(commits=commits))
    slots = history.years["2024"].weekday_hour
    assert slots == {"Mon-00": 1, "Sun-00": 1, "Sun-01": 2, "Sun-02": 1}
    assert history.months["2024-07"].commits == 1
    assert "2024-06" not in history.months or history.months["2024-06"].commits == 0


def test_calendar_dates_are_used_as_given_and_never_spread_into_hours():
    calendar = {
        date(2024, 2, 1): 7,
        date(2024, 2, 2): 0,
    }
    history = build_history(make_snapshot(calendar=calendar))
    feb = history.months["2024-02"]
    assert (feb.contributions, feb.days_covered) == (7, 2)
    assert history.years == {} or all(not y.weekday_hour for y in history.years.values())


def test_calendar_ignores_days_before_account_creation():
    calendar = {
        date(2023, 12, 31): 5,
        date(2024, 1, 1): 1,
    }
    history = build_history(make_snapshot(calendar=calendar))
    assert "2023-12" not in history.months


def test_reviews_and_external_prs_count_as_collaboration():
    snapshot = make_snapshot(
        pull_requests=[
            PullRequest(repo="org/b", number=1, created_at=utc(2024, 5, 1, 9)),
            PullRequest(repo="cjrace/a", number=2, created_at=utc(2024, 5, 1, 9)),
        ],
        reviews=[Review(repo="org/b", submitted_at=utc(2024, 5, 1, 9))],
    )
    may = build_history(snapshot).months["2024-05"]
    assert (may.prs_opened, may.reviews, may.collaborative) == (2, 1, 2)
    assert (may.repos_contributed.own, may.repos_contributed.org) == (1, 1)


def history_with(months: dict[str, tuple[int, int]], updated=date(2025, 6, 1)) -> History:
    return History(
        updated=updated,
        account_created=date(2023, 12, 1),
        months={key: MonthStats(contributions=c, days_covered=d) for key, (c, d) in months.items()},
    )


def test_favourite_month_normalises_for_month_length():
    # January has more contributions in total, but February has more per day.
    history = history_with({"2024-01": (62, 31), "2024-02": (60, 29)})
    month, rate = favourite_month(history)
    assert month == 2
    assert round(rate, 3) == round(60 / 29, 3)


def test_favourite_month_handles_partial_months_and_years():
    # December 2023 only covered 5 days (account created mid-month).
    # Each year's rate counts equally: (15/5 + 31/31) / 2 = 2.0 beats November's 1.5.
    history = history_with({"2023-12": (15, 5), "2024-12": (31, 31), "2024-11": (45, 30)})
    month, rate = favourite_month(history)
    assert month == 12
    assert rate == 2.0
    assert favourite_month(history_with({})) is None


def test_longest_streak():
    days = {
        date(2024, 1, 1): 1,
        date(2024, 1, 2): 3,
        date(2024, 1, 3): 0,
        date(2024, 1, 4): 1,
        date(2024, 1, 5): 1,
        date(2024, 1, 6): 2,
    }
    assert longest_streak(days) == Streak(days=3, start=date(2024, 1, 4), end=date(2024, 1, 6))
    assert longest_streak({}) is None


def test_summary_totals_and_last_twelve_months(snapshot):
    history = build_history(snapshot)
    summary = summarise(history)
    assert summary.as_of == date(2025, 6, 15)
    assert summary.all_time.prs_opened == 40
    assert summary.all_time.reviews == 30
    assert summary.last_year.contributions == sum(
        m.contributions for k, m in history.months.items() if k >= "2024-07"
    )
    assert sum(summary.weekday_totals) == summary.timed_events == sum(summary.hour_totals)
    assert abs(sum(lang.share for lang in summary.languages) - 1) < 0.01
    assert "JavaScript" not in {lang.name for lang in summary.languages}  # excluded repo only
    labels = [r.label for r in summary.records]
    assert labels[0] == "Longest streak"
    assert "Favourite month" in labels


def test_summary_of_empty_history():
    empty = History(updated=date(2025, 1, 1), account_created=date(2025, 1, 1))
    summary = summarise(empty)
    assert summary.languages == []
    assert summary.top_slot is None
    assert summary.records == []


def test_repositories_in_last_twelve_months_are_distinct_and_never_exceed_all_time(snapshot):
    history = build_history(snapshot)
    recent = history.repos_contributed_last_12_months.total
    assert 0 < recent <= history.repos_contributed_all_time.total
    # Distinct repositories are not the sum of monthly counts.
    monthly = sum(m.repos_contributed.total for k, m in history.months.items() if k >= "2024-07")
    assert recent <= monthly


def test_first_timed_month_is_the_first_month_with_a_timestamped_event(snapshot):
    history = build_history(snapshot)
    summary = summarise(history)
    expected = min(k for k, m in history.months.items() if m.commits + m.prs_opened + m.reviews > 0)
    assert summary.first_timed_month == expected


def test_busiest_single_day_record(snapshot):
    history = build_history(snapshot)
    summary = summarise(history)
    best = max(sorted(snapshot.calendar), key=lambda day: snapshot.calendar[day])
    record = next(r for r in summary.records if r.label == "Busiest single day")
    assert record.value == f"{best:%d %b %Y}"
    assert record.detail == f"{snapshot.calendar[best]:,} contributions"
