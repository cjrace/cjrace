import xml.etree.ElementTree as ET
from datetime import date

import pytest

from mystats.cards import languages_context, render_cards
from mystats.history import History
from mystats.stats import build_history, summarise

SVG = "{http://www.w3.org/2000/svg}"


@pytest.fixture
def summary(snapshot):
    return summarise(build_history(snapshot), snapshot.calendar)


@pytest.fixture
def empty_summary():
    return summarise(History(updated=date(2025, 1, 1), account_created=date(2025, 1, 1)), {})


@pytest.mark.parametrize("which", ["summary", "empty_summary"])
def test_cards_are_valid_accessible_svg(which, request):
    cards = render_cards(request.getfixturevalue(which))
    assert set(cards) == {"stats.svg", "top-langs.svg", "habits.svg", "records.svg"}
    for content in cards.values():
        root = ET.fromstring(content)
        assert root.tag == f"{SVG}svg"
        assert root.findtext(f"{SVG}title")
        assert root.findtext(f"{SVG}desc")


def test_descriptions_carry_the_figures(summary):
    cards = render_cards(summary)
    assert "Contributions: " in cards["stats.svg"]
    assert "Share of lines changed" in cards["top-langs.svg"]
    assert "Busiest day" in cards["habits.svg"]
    assert "Longest streak" in cards["records.svg"]


def test_a_full_languages_card_keeps_rows_clear_of_the_footer(summary):
    summary.languages = (summary.languages * 5)[:11]  # ten languages plus "Other"
    context = languages_context(summary)
    bar_bottom = context["rows"][-1]["y"] + 13
    first_footer_baseline = context["height"] - 14 - (len(context["footer_lines"]) - 1) * 14
    assert bar_bottom <= first_footer_baseline - 11
