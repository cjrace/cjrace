from datetime import date

from mystats.processing import history as history_file
from mystats.processing.github_stats import build_history
from mystats.processing.history import (
    METHODOLOGY_VERSION,
    History,
    MonthStats,
    RepoCounts,
    YearStats,
    merge,
)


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


def test_final_periods_are_kept_and_open_periods_refreshed():
    existing = make(
        date(2025, 3, 5), {"2025-01": 1, "2025-02": 2, "2025-03": 3}, {"2024": 9, "2025": 9}
    )
    fresh = make(
        date(2025, 3, 12), {"2025-01": 10, "2025-02": 20, "2025-03": 30}, {"2024": 1, "2025": 1}
    )
    merged = merge(existing, fresh)
    assert {k: m.commits for k, m in merged.months.items()} == {
        "2025-01": 1,  # ended before the last update: final
        "2025-02": 2,  # ended 28 Feb, last update 5 Mar: final
        "2025-03": 30,  # still open at the last update: refreshed
    }
    assert merged.years["2024"].restricted_contributions == 9
    assert merged.years["2025"].restricted_contributions == 1
    assert merged.updated == date(2025, 3, 12)


def test_month_ending_on_update_day_is_not_final():
    existing = make(date(2025, 2, 28), {"2025-02": 2})
    fresh = make(date(2025, 3, 2), {"2025-02": 5})
    assert merge(existing, fresh).months["2025-02"].commits == 5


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


def test_rerun_produces_identical_file(tmp_path, snapshot, settings):
    path = tmp_path / "data" / "github-history.json"
    fresh = build_history(snapshot, settings)
    history_file.write(path, merge(history_file.read(path), fresh))
    first = path.read_bytes()
    history_file.write(path, merge(history_file.read(path), build_history(snapshot, settings)))
    assert path.read_bytes() == first
    assert b"\r\n" not in first


def test_file_is_sorted_and_contains_no_repository_names(tmp_path, snapshot, settings):
    from conftest import PRIVATE_NAMES

    path = tmp_path / "history.json"
    history_file.write(path, build_history(snapshot, settings))
    text = path.read_text(encoding="utf-8")
    for name in PRIVATE_NAMES:
        assert name not in text
    keys = list(history_file.read(path).months)
    assert keys == sorted(keys)


def test_missing_file_reads_as_none(tmp_path):
    assert history_file.read(tmp_path / "nope.json") is None
