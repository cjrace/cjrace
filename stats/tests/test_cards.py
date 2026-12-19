import xml.etree.ElementTree as ET
from datetime import date

import pytest

from mystats.cards import GAP, languages_context, render_cards
from mystats.history import History
from mystats.stats import build_history, summarise

SVG = "{http://www.w3.org/2000/svg}"


@pytest.fixture
def summary(snapshot):
    return summarise(build_history(snapshot))


@pytest.fixture
def empty_summary():
    return summarise(History(updated=date(2025, 1, 1), account_created=date(2025, 1, 1)))


@pytest.mark.parametrize("which", ["summary", "empty_summary"])
def test_cards_are_valid_accessible_svg(which, request):
    images = render_cards(request.getfixturevalue(which))
    assert set(images) == {"cards-wide.svg", "cards-phone.svg"}
    for content in images.values():
        root = ET.fromstring(content)
        assert root.tag == f"{SVG}svg"
        assert root.findtext(f"{SVG}title")
        assert root.findtext(f"{SVG}desc")
        assert len(root.findall(f"{SVG}svg")) == 4


def test_descriptions_carry_the_figures(summary):
    for content in render_cards(summary).values():
        desc = ET.fromstring(content).findtext(f"{SVG}desc")
        for expected in (
            "Contributions: ",
            "Share of lines changed",
            "Busiest day",
            "Longest streak",
        ):
            assert expected in desc


def edges(content: str) -> tuple[list[tuple[int, int, int, int]], int, int]:
    root = ET.fromstring(content)
    boxes = []
    for card in root.findall(f"{SVG}svg"):
        x, y, width, height = (int(card.get(k)) for k in ("x", "y", "width", "height"))
        boxes.append((x, y, x + width, y + height))
    return boxes, int(root.get("width")), int(root.get("height"))


def test_cards_line_up_with_equal_gaps(summary):
    images = render_cards(summary)
    (stats, habits, records, languages), width, height = edges(images["cards-wide.svg"])
    assert stats[1] == records[1] == languages[1] == 0
    assert habits[3] == records[3] == languages[3] == height
    assert languages[2] == width
    assert {habits[1] - stats[3], records[0] - stats[2], languages[0] - records[2]} == {GAP}

    (stats, habits, languages, records), width, height = edges(images["cards-phone.svg"])
    assert stats[2] == habits[2] == records[2] == width
    assert languages[3] == records[3] == height
    assert {habits[1] - stats[3], languages[1] - habits[3], records[0] - languages[2]} == {GAP}


def test_a_full_languages_card_keeps_rows_clear_of_the_footer(summary):
    summary.languages = (summary.languages * 5)[:11]  # ten languages plus "Other"
    context = languages_context(summary)
    bar_bottom = context["rows"][-1]["y"] + 13
    first_footer_baseline = context["height"] - 14 - (len(context["footer_lines"]) - 1) * 14
    assert bar_bottom <= first_footer_baseline - 11
