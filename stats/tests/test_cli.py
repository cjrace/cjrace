import pytest
from conftest import SNAPSHOT

from mystats import cli
from mystats.cli import main
from mystats.core.http import RateLimitError


def build(out) -> int:
    return main(
        ["github", "build", "--source", "fixtures", "--fixture", str(SNAPSHOT), "--out", str(out)]
    )


def test_build_then_rebuild_is_byte_identical(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert build(tmp_path / "profile") == 0
    files = sorted(p for p in (tmp_path / "profile").rglob("*") if p.is_file())
    assert [p.name for p in files] == [
        "blank.svg",
        "github-history.json",
        "habits.svg",
        "records.svg",
        "stats.svg",
        "top-langs.svg",
    ]
    first = {p: p.read_bytes() for p in files}
    assert build(tmp_path / "profile") == 0
    assert {p: p.read_bytes() for p in files} == first


def test_validate_command(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    build(tmp_path / "profile")
    assert main(["validate", str(tmp_path / "profile"), "--denylist", "secret-tool-sentinel"]) == 0
    assert main(["validate", str(tmp_path / "profile"), "--denylist", "Cam Race"]) == 1


def test_fixtures_source_requires_fixture(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["github", "build", "--source", "fixtures", "--out", str(tmp_path)]) == 2


def test_api_errors_do_not_print_urls(tmp_path, monkeypatch, capsys):
    from mystats.core.http import ApiError

    def fail(settings, **kwargs):
        raise ApiError(500, "https://api.github.com/repos/acme/secret-tool-sentinel/commits")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "collect_from_api", fail)
    assert main(["github", "build", "--out", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert "secret-tool-sentinel" not in captured.err + captured.out
    assert "HTTP 500" in captured.err


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (RateLimitError(403, "https://api.github.com/repos/acme/secret"), "rate limited"),
        (KeyError("acme/secret"), "KeyError"),
    ],
)
def test_failures_are_reported_without_names(monkeypatch, tmp_path, capsys, raised, expected):
    def fail(*args, **kwargs):
        raise raised

    monkeypatch.setattr(cli, "collect_from_api", fail)
    assert main(["github", "build", "--out", str(tmp_path)]) == 1
    error = capsys.readouterr().err
    assert expected in error
    assert "acme" not in error


def test_later_runs_only_read_recent_detail(tmp_path, monkeypatch, snapshot):
    windows = []

    def collect(settings, window=None):
        windows.append(window)
        return snapshot

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "collect_from_api", collect)
    for _ in range(2):
        assert main(["github", "build", "--out", str(tmp_path)]) == 0
    assert windows[0] is None
    assert windows[1] is not None
