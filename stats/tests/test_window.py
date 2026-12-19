"""Skipping old detail must not change anything that gets published."""

from datetime import UTC, date, datetime

import respx
from test_collect import mock_github, run

from mystats.processing import history as history_file
from mystats.processing.github_stats import build_history, coverage_summary, detail_window
from mystats.sources.github.collect import DetailWindow


def merged(previous, snapshot, settings):
    fresh = build_history(snapshot, settings)
    result = history_file.merge(previous, fresh)
    result.coverage = coverage_summary(result, fresh.coverage.notes)
    return result


def test_windowed_read_gives_the_same_history_as_a_full_read(snapshot, settings):
    for earlier in ("2024-01-03", "2024-07-31", "2025-04-10"):
        at = datetime.fromisoformat(f"{earlier}T12:00:00+00:00")
        previous = build_history(snapshot.model_copy(update={"retrieved_at": at}), settings)
        window = detail_window(previous, settings)

        trimmed = snapshot.model_copy(deep=True)
        for commit in trimmed.commits:
            if not window.needs_files(commit.authored_at):
                commit.files = None
        for pr in trimmed.pull_requests:
            if pr.merged_at and not window.needs_files(pr.merged_at):
                pr.files = None
            if pr.merged_at and not window.needs_pr_commits(pr.merged_at):
                pr.commits = None

        assert merged(previous, trimmed, settings) == merged(previous, snapshot, settings)


def test_window_starts_at_the_month_and_year_of_the_last_run(snapshot, settings):
    previous = build_history(snapshot, settings)
    previous.updated = date(2026, 12, 20)
    window = detail_window(previous, settings)
    assert window.files_since.date() == date(2026, 12, 1)
    assert window.pr_commits_since.date() == date(2026, 1, 1)


def test_full_read_without_a_usable_history(snapshot, settings):
    assert detail_window(None, settings) is None
    previous = build_history(snapshot, settings)
    previous.methodology_version += 1
    assert detail_window(previous, settings) is None


def test_old_detail_is_not_requested():
    with respx.mock(assert_all_called=False) as router:
        details = mock_github(router)
        since = datetime(2026, 1, 1, tzinfo=UTC)
        snapshot, _ = run(None, DetailWindow(files_since=since, pr_commits_since=since))
        assert all(route.call_count == 0 for route in details.values())
    assert len(snapshot.commits) == 2  # still listed and counted
