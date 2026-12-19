from datetime import date

import pytest
from conftest import PRIVATE_NAMES

from mystats.processing.github_stats import build_history, summarise
from mystats.processing.history import History
from mystats.publishing.cards import languages_context, render_cards, write_cards
from mystats.publishing.validate import validate_directory, validate_svg


@pytest.fixture
def cards(snapshot, settings) -> dict[str, str]:
    return render_cards(summarise(build_history(snapshot, settings), snapshot, settings))


def test_rendering_is_deterministic(snapshot, settings, cards):
    again = render_cards(summarise(build_history(snapshot, settings), snapshot, settings))
    assert again == cards


def test_cards_pass_validation(tmp_path, snapshot, settings):
    write_cards(summarise(build_history(snapshot, settings), snapshot, settings), tmp_path)
    assert validate_directory(tmp_path, PRIVATE_NAMES) == []


def test_cards_never_contain_repository_names(cards):
    for name, content in cards.items():
        for private in PRIVATE_NAMES:
            assert private not in content, f"{private} leaked into {name}"


def test_cards_have_accessible_descriptions(cards):
    assert "Contributions: " in cards["stats.svg"]
    assert "Share of lines changed" in cards["top-langs.svg"]
    assert "Busiest day" in cards["habits.svg"]
    assert "Longest streak" in cards["records.svg"]


def test_empty_history_still_renders_valid_cards(tmp_path, settings):
    empty = History(updated=date(2025, 1, 1), account_created=date(2025, 1, 1))
    write_cards(summarise(empty, None, settings), tmp_path)
    assert validate_directory(tmp_path) == []


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("<script>alert(1)</script>", "contains <script>"),
        ('<image href="https://example.com/x.png"/>', "external reference"),
        ("<style>@import url(https://fonts.example/x.css);</style>", "external resource"),
        ('<rect onload="x()"/>', "event handler"),
    ],
)
def test_validator_rejects_unsafe_svg(tmp_path, body, problem):
    path = tmp_path / "bad.svg"
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg"><title>t</title><desc>d</desc>{body}</svg>',
        encoding="utf-8",
    )
    assert any(problem in error for error in validate_svg(path))


def test_validator_requires_title_and_description(tmp_path):
    path = tmp_path / "bad.svg"
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
    errors = validate_svg(path)
    assert any("<title>" in e for e in errors)
    assert any("<desc>" in e for e in errors)


def test_validator_reports_missing_cards_and_denylisted_terms(tmp_path, snapshot, settings):
    write_cards(summarise(build_history(snapshot, settings), snapshot, settings), tmp_path)
    (tmp_path / "records.svg").unlink()
    errors = validate_directory(tmp_path, ["Cam Race"])
    assert "records.svg: missing" in errors
    assert any("denylisted" in e for e in errors)


def test_a_full_languages_card_keeps_rows_clear_of_the_footer(snapshot, settings):
    summary = summarise(build_history(snapshot, settings), snapshot, settings)
    summary.languages = (summary.languages * 5)[:11]  # ten languages plus "Other"
    context = languages_context(summary)
    bar_bottom = context["rows"][-1]["y"] + 13
    first_footer_baseline = context["height"] - 14 - (len(context["footer_lines"]) - 1) * 14
    assert bar_bottom <= first_footer_baseline - 11
