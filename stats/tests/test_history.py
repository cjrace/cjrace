from datetime import UTC, date, datetime, timedelta

from mystats import history as history_file
from mystats.history import (
    METHODOLOGY_VERSION,
    BusiestDay,
    History,
    MonthStats,
    RepoCounts,
    Streak,
    YearStats,
    merge,
)
from mystats.models import DetailWindow, PullRequest, PullRequestCommit, Snapshot
from mystats.stats import build_history, detail_window


def make(
    updated: date, months: dict[str, int], years: dict[str, int] | None = None, **kw
) -> History:
    return History(
        updated=updated,
        account_created=date(2024, 1, 1),
        months={k: MonthStats(commits=v, lines_changed={"R": v}) for k, v in months.items()},
        years={k: YearStats(restricted_contributions=v) for k, v in (years or {}).items()},
        **kw,
    )


def test_counts_never_fall_and_open_periods_take_new_lines():
    existing = make(
        date(2025, 3, 5), {"2025-01": 5, "2025-02": 2, "2025-03": 3}, {"2024": 9, "2025": 9}
    )
    fresh = make(
        date(2025, 3, 12), {"2025-01": 1, "2025-02": 20, "2025-03": 1}, {"2024": 1, "2025": 1}
    )
    merged = merge(existing, fresh)
    assert {k: m.commits for k, m in merged.months.items()} == {
        "2025-01": 5,  # finished, and some work can no longer be read
        "2025-02": 20,  # finished, but more work has since been merged
        "2025-03": 3,  # still open, and this run could read less than the last one
    }
    assert merged.months["2025-03"].lines_changed == {"R": 1}  # still open: recalculated
    assert merged.months["2025-02"].lines_changed == {"R": 2}  # old files are not re-read
    assert merged.years["2024"].restricted_contributions == 9
    assert merged.years["2025"].restricted_contributions == 1
    assert merged.updated == date(2025, 3, 12)


def test_month_ending_on_update_day_is_not_finished():
    existing = make(date(2025, 2, 28), {"2025-02": 5})
    fresh = make(date(2025, 3, 2), {"2025-02": 2})
    assert merge(existing, fresh).months["2025-02"].lines_changed == {"R": 2}


def test_a_token_that_reads_less_does_not_remove_current_work():
    """A run by hand can see a private pull request that the weekly run cannot."""
    now = datetime(2025, 1, 12, tzinfo=UTC)
    full = late_merge(now, DetailWindow())
    by_hand = build_history(full)
    limited = full.model_copy(
        update={"pull_requests": [], "retrieved_at": datetime(2025, 1, 19, tzinfo=UTC)}
    )
    weekly = build_history(limited, by_hand)
    assert weekly.months["2025-01"].prs_opened == 1
    assert weekly.years["2025"].weekday_hour == by_hand.years["2025"].weekday_hour
    assert sum(weekly.years["2025"].weekday_hour.values()) == 1
    # A moving window has to be able to fall, so this is always recalculated.
    assert weekly.repos_contributed_last_12_months.total == 0


def late_merge(now: datetime, window: DetailWindow) -> Snapshot:
    """Work written on 8 January and 30 December 2025, merged the following month."""
    days = {1: datetime(2025, 1, 8, 12, tzinfo=UTC), 2: datetime(2025, 12, 30, 12, tzinfo=UTC)}
    merges = {1: datetime(2025, 2, 10, tzinfo=UTC), 2: datetime(2026, 1, 20, tzinfo=UTC)}
    pull_requests = []
    for number, written in days.items():
        if written > now:
            continue
        merged = merges[number] if merges[number] <= now else None
        read = merged is not None and merged >= window.pr_commits_since
        commits = [
            PullRequestCommit(sha=f"{number}-{i}", authored_at=when, author_login="cjrace")
            for i, when in enumerate(written.replace(minute=m) for m in range(5))
        ]
        pull_requests.append(
            PullRequest(
                repo="org/b",
                number=number,
                created_at=written,
                merged_at=merged,
                commits=commits if read else None,
            )
        )
    # GitHub's calendar also gains the commits once they are merged.
    calendar = {
        written.date(): 6 if merges[number] <= now else 1
        for number, written in days.items()
        if written <= now
    }
    return Snapshot(
        account_created=datetime(2025, 1, 1, tzinfo=UTC),
        retrieved_at=now,
        repositories={"org/b": "org"},
        calendar=calendar,
        pull_requests=pull_requests,
    )


def test_weekly_runs_add_work_merged_after_its_month_or_year_ended():
    now, end = datetime(2025, 1, 5, tzinfo=UTC), datetime(2027, 3, 1, tzinfo=UTC)
    history = None
    while now < end:
        history = build_history(late_merge(now, detail_window(history)), history)
        now += timedelta(days=7)

    for month in ("2025-01", "2025-12"):
        assert history.months[month].commits == 5
        assert history.months[month].contributions == 6
    # Ten commits and two opened pull requests.
    assert sum(history.years["2025"].weekday_hour.values()) == 12


def test_detail_for_lost_repositories_survives():
    existing = make(date(2025, 3, 5), {"2024-05": 7})
    fresh = make(date(2025, 3, 12), {})
    merged = merge(existing, fresh)
    assert merged.months["2024-05"].lines_changed == {"R": 7}


def test_methodology_change_rebuilds_everything():
    existing = make(date(2025, 3, 5), {"2024-05": 7})
    existing.methodology_version = METHODOLOGY_VERSION - 1
    fresh = make(date(2025, 3, 12), {"2024-05": 1})
    assert merge(existing, fresh).months["2024-05"].commits == 1


def test_first_run_uses_fresh_history():
    fresh = make(date(2025, 3, 12), {"2024-05": 1})
    assert merge(None, fresh) == fresh


def test_all_time_repositories_never_decrease():
    existing = make(date(2025, 3, 5), {}, repos_contributed_all_time=RepoCounts(own=5, org=2))
    fresh = make(date(2025, 3, 12), {}, repos_contributed_all_time=RepoCounts(own=4, org=3))
    assert merge(existing, fresh).repos_contributed_all_time == RepoCounts(own=5, org=3)


def streak(days: int) -> Streak:
    return Streak(days=days, start=date(2024, 1, 1), end=date(2024, 1, days))


def test_streak_and_busiest_day_can_rise_but_never_fall():
    low = {
        "longest_streak": streak(3),
        "busiest_day": BusiestDay(date=date(2024, 1, 1), contributions=5),
    }
    high = {
        "longest_streak": streak(9),
        "busiest_day": BusiestDay(date=date(2024, 2, 1), contributions=8),
    }
    for old, new in ((low, high), (high, low), (high, {}), ({}, high)):
        merged = merge(make(date(2025, 3, 5), {}, **old), make(date(2025, 3, 12), {}, **new))
        assert merged.longest_streak == high["longest_streak"]
        assert merged.busiest_day == high["busiest_day"]


def test_missing_file_reads_as_none(tmp_path):
    assert history_file.read(tmp_path / "nope.json") is None


def test_reading_only_recent_detail_gives_the_same_history_as_reading_everything(snapshot):
    for year, month, day in ((2024, 1, 3), (2024, 7, 31), (2025, 4, 10)):
        earlier = datetime(year, month, day, 12, tzinfo=UTC)
        previous = build_history(snapshot.model_copy(update={"retrieved_at": earlier}))
        window = detail_window(previous)

        trimmed = snapshot.model_copy(deep=True)
        for commit in trimmed.commits:
            if commit.authored_at < window.files_since:
                commit.files = None
        for pr in trimmed.pull_requests:
            if pr.merged_at and pr.merged_at < window.files_since:
                pr.files = None
            if pr.merged_at and pr.merged_at < window.pr_commits_since:
                pr.commits = None

        assert build_history(trimmed, previous) == build_history(snapshot, previous)


def test_detail_window_covers_the_last_12_months_and_the_year_they_start_in():
    window = detail_window(make(date(2026, 11, 1), {}))
    assert window.files_since.date() == date(2026, 11, 1)
    assert window.pr_commits_since.date() == date(2025, 1, 1)

    window = detail_window(make(date(2026, 12, 20), {}))
    assert window.files_since.date() == date(2026, 12, 1)
    assert window.pr_commits_since.date() == date(2026, 1, 1)


def test_everything_is_read_without_a_usable_history():
    outdated = make(date(2026, 12, 20), {})
    outdated.methodology_version = METHODOLOGY_VERSION - 1
    assert detail_window(None) == detail_window(outdated) == DetailWindow()
