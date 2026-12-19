import pytest

from mystats import cli
from mystats.client import ApiError, RateLimitError
from mystats.models import DetailWindow


@pytest.fixture
def run(tmp_path, monkeypatch, snapshot):
    """Run the command with collection replaced by ``collect``."""
    monkeypatch.setenv("GITHUB_TOKEN", "t")

    def run(collect=lambda client, window: snapshot) -> int:
        monkeypatch.setattr(cli, "collect", collect)
        return cli.main(["--out", str(tmp_path)])

    return run


def written(folder) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


def test_rebuilding_is_byte_identical_and_names_no_repository(run, tmp_path, snapshot, capsys):
    assert run() == 0
    first = written(tmp_path)
    assert sorted(first) == [
        "data/github-history.json",
        "habits.svg",
        "records.svg",
        "stats.svg",
        "top-langs.svg",
    ]
    assert run() == 0
    assert written(tmp_path) == first

    published = b"".join(first.values()).decode() + capsys.readouterr().out
    for repo in snapshot.repositories:
        for part in {repo, repo.split("/")[1]}:
            assert part not in published


def test_later_runs_only_read_recent_detail(run, snapshot):
    windows = []

    def collect(client, window):
        windows.append(window)
        return snapshot

    assert run(collect) == run(collect) == 0
    assert windows[0] == DetailWindow()
    assert windows[1].files_since.year == 2025


def test_nothing_is_written_if_a_repository_name_would_leak(run, tmp_path, snapshot, capsys):
    snapshot.notes.append("Could not read example-org/Secret-Tool")
    assert run() == 1
    assert written(tmp_path) == {}
    assert "secret-tool" not in capsys.readouterr().err.lower()


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (ApiError(500), "HTTP 500"),
        (RateLimitError("still rate limited by GitHub"), "rate limited"),
        (KeyError("acme/secret"), "KeyError"),
    ],
)
def test_failures_are_reported_without_names(run, capsys, raised, expected):
    def fail(client, window):
        raise raised

    assert run(fail) == 1
    error = capsys.readouterr().err
    assert expected in error
    assert "acme" not in error


def test_a_token_is_required(monkeypatch, tmp_path):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        cli.main(["--out", str(tmp_path)])
