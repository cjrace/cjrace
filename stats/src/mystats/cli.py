"""Command-line interface: ``mystats <source> <command>``."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from mystats import __version__
from mystats.core.config import Settings
from mystats.core.http import ApiError, RateLimitError
from mystats.processing import history as history_file
from mystats.processing.github_stats import (
    build_history,
    coverage_summary,
    detail_window,
    summarise,
)
from mystats.publishing.cards import write_cards
from mystats.publishing.validate import HISTORY_PATH, validate_directory
from mystats.sources.github.collect import collect_from_api, load_snapshot


def _build(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config, cache_dir=args.cache_dir)
    out = Path(args.out)
    history_path = Path(args.history) if args.history else out / HISTORY_PATH
    previous = history_file.read(history_path)
    if args.source == "fixtures":
        if not args.fixture:
            print("--fixture is required with --source fixtures", file=sys.stderr)
            return 2
        snapshot = load_snapshot(Path(args.fixture))
    else:
        window = None if args.save_snapshot else detail_window(previous, settings)
        snapshot = collect_from_api(settings, window=window)

    if args.save_snapshot:
        Path(args.save_snapshot).parent.mkdir(parents=True, exist_ok=True)
        Path(args.save_snapshot).write_text(
            snapshot.model_dump_json(indent=2), encoding="utf-8", newline="\n"
        )

    fresh = build_history(snapshot, settings)
    merged = history_file.merge(previous, fresh)
    merged.coverage = coverage_summary(merged, fresh.coverage.notes)
    history_file.write(history_path, merged)

    summary = summarise(merged, snapshot, settings)
    for path in write_cards(summary, out):
        print(f"wrote {path}")
    print(f"wrote {history_path}")
    counts = ", ".join(f"{k}={v}" for k, v in sorted(snapshot.coverage.counts.items()))
    print(f"coverage: {counts}")
    for note in snapshot.coverage.notes:
        print(f"note: {note}")
    return 0


def _validate(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config)
    denylist = [*settings.denylist, *(args.denylist or [])]
    errors = validate_directory(Path(args.directory), denylist)
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"{args.directory}: all checks passed")
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="mystats", description=__doc__)
    root.add_argument("--version", action="version", version=f"mystats {__version__}")
    root.add_argument("--config", type=Path, help="path to mystats.toml")
    root.add_argument("-v", "--verbose", action="store_true")
    sources = root.add_subparsers(dest="group", required=True)

    github = sources.add_parser("github", help="GitHub statistics and profile cards")
    commands = github.add_subparsers(dest="command", required=True)

    build = commands.add_parser("build", help="collect data, update history and render cards")
    build.add_argument("--out", required=True, help="directory for the SVG cards")
    build.add_argument("--source", choices=["api", "fixtures"], default="api")
    build.add_argument("--fixture", help="snapshot JSON to use with --source fixtures")
    build.add_argument("--cache-dir", help="response cache directory")
    build.add_argument("--history", help="history JSON (default: OUT/data/github-history.json)")
    build.add_argument(
        "--save-snapshot", help="write the raw snapshot here (private: do not publish)"
    )
    build.set_defaults(func=_build)

    validate = sources.add_parser("validate", help="check generated cards before publishing")
    validate.add_argument("directory")
    validate.add_argument("--denylist", nargs="*", help="terms that must not appear")
    validate.set_defaults(func=_validate)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    started = datetime.now()
    try:
        result = args.func(args)
    except RateLimitError:
        print(
            "error: still rate limited by the GitHub API after waiting; try again later",
            file=sys.stderr,
        )
        return 1
    except ApiError as error:
        # Never print the URL: it can contain private repository names and
        # Actions logs on public repositories are public.
        print(f"error: the GitHub API returned HTTP {error.status}", file=sys.stderr)
        return 1
    except Exception as error:
        if args.verbose:
            raise
        # A traceback or message can quote repository names or file paths.
        print(
            f"error: {type(error).__name__} (run locally with -v for details)",
            file=sys.stderr,
        )
        return 1
    logging.info("finished in %.1fs", (datetime.now() - started).total_seconds())
    return result


if __name__ == "__main__":
    raise SystemExit(main())
