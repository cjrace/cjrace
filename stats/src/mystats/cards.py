"""Draw the profile cards from a :class:`PublicSummary`.

All four cards share one image, so that the gaps between them are exact at any
size. There is one arrangement for wide screens and one for phones.
"""

from __future__ import annotations

from datetime import date

from jinja2 import Environment, PackageLoader, StrictUndefined

from mystats.config import DISPLAY_NAME
from mystats.stats import WEEKDAYS, PublicSummary

WIDTH = 467
HEIGHT = 205
TALL_WIDTH = 228
GAP = WIDTH - 2 * TALL_WIDTH  # so two tall cards are as wide as one wide card
TALL_HEIGHT = 2 * HEIGHT + GAP  # and one tall card is as high as two wide cards

# Top left corner of each card.
LAYOUTS = {
    "cards-wide.svg": {
        "stats": (0, 0),
        "habits": (0, HEIGHT + GAP),
        "records": (WIDTH + GAP, 0),
        "top-langs": (WIDTH + TALL_WIDTH + 2 * GAP, 0),
    },
    "cards-phone.svg": {
        "stats": (0, 0),
        "habits": (0, HEIGHT + GAP),
        "top-langs": (0, 2 * (HEIGHT + GAP)),
        "records": (TALL_WIDTH + GAP, 2 * (HEIGHT + GAP)),
    },
}
HEAT_COLORS = ("#3b4252", "#5e81ac", "#81a1c1", "#88c0d0", "#8fbcbb")
STAT_COLORS = ("#88c0d0", "#81a1c1", "#5e81ac", "#a3be8c", "#ebcb8b", "#b48ead")
FULL_WEEKDAYS = {
    "Mon": "Monday",
    "Tue": "Tuesday",
    "Wed": "Wednesday",
    "Thu": "Thursday",
    "Fri": "Friday",
    "Sat": "Saturday",
    "Sun": "Sunday",
}


def _env() -> Environment:
    return Environment(
        loader=PackageLoader("mystats"),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        undefined=StrictUndefined,
    )


def _num(value: int) -> str:
    return f"{value:,}"


def _first_label(summary: PublicSummary, long: bool = False) -> str:
    key = summary.first_timed_month or f"{summary.since:%Y-%m}"
    return date(int(key[:4]), int(key[5:7]), 1).strftime("%B %Y" if long else "%b %Y")


def _pct(share: float) -> str:
    return f"{share * 100:.1f}%"


def _base(
    heading: str,
    title: str,
    desc: str,
    footer: list[str],
    *,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> dict:
    return {
        "width": width,
        "height": height,
        "heading": heading,
        "title": title,
        "desc": desc,
        "footer_lines": footer,
    }


def stats_context(summary: PublicSummary) -> dict:
    a, r = summary.all_time, summary.last_year
    rows = [
        ("Contributions", a.contributions, r.contributions),
        ("Commits, incl. PR branches", a.commits, r.commits),
        ("Pull requests opened", a.prs_opened, r.prs_opened),
        ("Pull requests merged", a.prs_merged, r.prs_merged),
        ("Code reviews", a.reviews, r.reviews),
    ]
    desc = "; ".join(
        f"{label}: {_num(all_time)} all time, {_num(recent)} in the last 12 months"
        for label, all_time, recent in rows
    )
    desc += (
        f"; repositories contributed to: {_num(summary.repos_contributed)} all time, "
        f"{_num(summary.repos_contributed_last_year)} in the last 12 months."
    )
    view_rows = [
        {"label": label, "all_time": _num(x), "recent": _num(y), "color": STAT_COLORS[i]}
        for i, (label, x, y) in enumerate(rows)
    ]
    view_rows.append(
        {
            "label": "Repositories contributed to",
            "all_time": _num(summary.repos_contributed),
            "recent": _num(summary.repos_contributed_last_year),
            "color": STAT_COLORS[5],
        }
    )
    return {
        **_base(
            heading=f"{DISPLAY_NAME}'s GitHub activity",
            title=f"{DISPLAY_NAME}'s GitHub activity",
            desc=desc,
            footer=[
                f"Since {summary.since:%b %Y} · data to {summary.as_of:%d %b %Y}"
                " · public and private work"
            ],
        ),
        "rows": view_rows,
    }


def languages_context(summary: PublicSummary) -> dict:
    top = max((lang.share for lang in summary.languages), default=0)
    bar_width = TALL_WIDTH - 50
    rows = [
        {
            "y": 64 + index * 27,
            "name": lang.name,
            "percent": _pct(lang.share),
            "color": lang.color,
            "bar": round(bar_width * lang.share / top, 1) if top else 0,
        }
        for index, lang in enumerate(summary.languages)
    ]
    desc = (
        "Share of lines changed in my commits and merged pull requests: "
        + ", ".join(f"{lang.name} {_pct(lang.share)}" for lang in summary.languages)
        + f". {_pct(summary.lines_excluded_share)} of changed lines were excluded as data, "
        "generated or vendored files, "
        f"and {_pct(summary.classified_share)} of contributions could be classified."
    )
    return {
        **_base(
            heading="Languages I write",
            title="Contribution-weighted programming languages",
            desc=desc,
            footer=[
                "Lines changed in my commits and PRs",
                "Excludes data, generated, vendored:",
                f"{_pct(summary.lines_excluded_share)} of all changed lines",
                f"{_pct(summary.classified_share)} of contributions classified",
            ],
            width=TALL_WIDTH,
            height=TALL_HEIGHT,
        ),
        "rows": rows,
        "bar_width": bar_width,
    }


def habits_context(summary: PublicSummary) -> dict:
    peak = max((max(row) for row in summary.heatmap), default=0)

    def colour(count: int) -> str:
        if not count or not peak:
            return HEAT_COLORS[0]
        level = min(4, 1 + int(3.999 * count / peak))
        return HEAT_COLORS[level]

    days = [
        {
            "label": label,
            "y": 50 + index * 12,
            "cells": [{"x": 55 + hour * 12, "color": colour(c)} for hour, c in enumerate(row)],
        }
        for index, (label, row) in enumerate(zip(WEEKDAYS, summary.heatmap, strict=True))
    ]
    top_hour = max(summary.hour_totals, default=0)
    bars = []
    for hour, count in enumerate(summary.hour_totals):
        height = round(24 * count / top_hour, 1) if top_hour else 0
        bars.append({"x": 55 + hour * 12, "y": round(160 - height, 1), "height": height})
    ticks = [{"x": 60 + h * 12, "label": f"{h:02d}"} for h in (0, 6, 12, 18)]

    facts = []
    if summary.top_slot:
        day, hour, _ = summary.top_slot
        facts.append({"label": "Busiest hour of week", "value": f"{day} {hour:02d}:00"})
    if summary.top_weekday:
        facts.append({"label": "Busiest day", "value": FULL_WEEKDAYS[summary.top_weekday]})
    if summary.top_hour is not None:
        facts.append(
            {
                "label": "Busiest time of day",
                "value": f"{summary.top_hour:02d}:00–{(summary.top_hour + 1) % 24:02d}:00",
            }
        )

    if summary.timed_events:
        desc = (
            f"Heatmap of {_num(summary.timed_events)} commits, pull requests and reviews since "
            f"{_first_label(summary, long=True)}, by "
            f"weekday and hour in UK time. Busiest day: {FULL_WEEKDAYS[summary.top_weekday]}. "
            f"Busiest time of day: {summary.top_hour:02d}:00. "
            f"Busiest hour of the week: {summary.top_slot[0]} {summary.top_slot[1]:02d}:00."
        )
    else:
        desc = "No timestamped activity yet."
    return {
        **_base(
            heading="Coding habits (all time)",
            title="Coding habits by weekday and hour, all time",
            desc=desc,
            footer=[
                f"All time, from {_first_label(summary)} · "
                f"{_num(summary.timed_events)} commits, PRs and reviews · UK time"
            ],
        ),
        "days": days,
        "hour_bars": bars,
        "ticks": ticks,
        "tick_y": 174,
        "facts": facts,
    }


def records_context(summary: PublicSummary) -> dict:
    shown = summary.records[:6]
    records = [
        {
            "y": 62 + index * 54,
            "label": record.label,
            "value": record.value,
            "detail": record.detail,
        }
        for index, record in enumerate(shown)
    ]
    desc = "; ".join(f"{r.label}: {r.value} ({r.detail})" for r in shown) + "."
    return {
        **_base(
            heading="Personal records",
            title="Personal GitHub records",
            desc=desc,
            footer=[f"Since {summary.since:%b %Y}", f"Data to {summary.as_of:%d %b %Y}"],
            width=TALL_WIDTH,
            height=TALL_HEIGHT,
        ),
        "records": records,
    }


def render_cards(summary: PublicSummary) -> dict[str, str]:
    env = _env()
    contexts = {
        "stats": stats_context(summary),
        "habits": habits_context(summary),
        "top-langs": languages_context(summary),
        "records": records_context(summary),
    }
    images = {}
    for name, layout in LAYOUTS.items():
        cards = [
            env.get_template(f"{card}.svg.j2").render(**contexts[card], x=x, y=y)
            for card, (x, y) in layout.items()
        ]
        images[name] = env.get_template("cards.svg.j2").render(
            width=max(x + contexts[card]["width"] for card, (x, _) in layout.items()),
            height=max(y + contexts[card]["height"] for card, (_, y) in layout.items()),
            title=f"{DISPLAY_NAME}'s GitHub statistics",
            desc=" ".join(
                f"{contexts[card]['title']}: {contexts[card]['desc']}" for card in layout
            ),
            cards=cards,
        )
    return images
