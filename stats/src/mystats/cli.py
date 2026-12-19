"""Build the profile cards: ``mystats --out profile/``."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from mystats import history
from mystats.cards import render_cards
from mystats.client import ApiError, Client, RateLimitError
from mystats.collect import collect
from mystats.models import Snapshot
from mystats.stats import build_history, detail_window, summarise

HISTORY_FILE = "data/github-history.json"


class LeakError(Exception):
    """A repository name was about to be published."""


def build(out: Path, snapshot: Snapshot, previous: history.History | None) -> None:
    """Update the history and write the cards, unless a repository name would leak."""
    merged = build_history(snapshot, previous)
    files = render_cards(summarise(merged, snapshot.calendar))
    files[HISTORY_FILE] = history.dumps(merged)

    for content in files.values():
        if any(repo.lower() in content.lower() for repo in snapshot.repositories):
            raise LeakError("a repository name appeared in the output; nothing was written")
    for name, content in files.items():
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def run(out: Path) -> None:
    previous = history.read(out / HISTORY_FILE)
    with Client(os.environ["GITHUB_TOKEN"]) as client:
        snapshot = collect(client, detail_window(previous))
    build(out, snapshot, previous)
    print(
        f"Built cards from {len(snapshot.repositories)} repositories, "
        f"{len(snapshot.commits)} commits, {len(snapshot.pull_requests)} pull requests "
        f"and {len(snapshot.reviews)} reviews."
    )
    for note in snapshot.notes:
        print(f"Note: {note}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mystats", description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="folder for the cards and history")
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="show progress and full errors"
    )
    args = parser.parse_args(argv)
    if not os.environ.get("GITHUB_TOKEN"):
        parser.error("set GITHUB_TOKEN to a read-only token")
    logging.basicConfig(format="%(message)s")
    logging.getLogger("mystats").setLevel(logging.INFO if args.verbose else logging.WARNING)

    try:
        run(args.out)
    except Exception as error:
        if args.verbose:
            raise
        # The workflow log is public, and other errors can quote names or paths.
        safe = isinstance(error, ApiError | RateLimitError | LeakError)
        detail = str(error) if safe else f"{type(error).__name__} (run locally with -v for details)"
        print(f"error: {detail}", file=sys.stderr)
        return 1
    return 0
