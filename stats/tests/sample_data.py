"""Invented GitHub history for the tests. Always the same, and contains no real data.

Run ``uv run python tests/sample_data.py`` to draw sample cards into ``out/``.
"""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from mystats.cli import build
from mystats.collect import RESTRICTED_NOTE
from mystats.models import (
    Commit,
    FileChange,
    PullRequest,
    PullRequestCommit,
    Review,
    Snapshot,
)

CREATED = datetime(2023, 3, 15, 10, 0, tzinfo=UTC)
RETRIEVED = datetime(2025, 6, 15, 0, 0, tzinfo=UTC)

REPOS = {
    "cjrace/own-r-package": "own",
    "example-org/dashboard": "org",
    "example-org/secret-tool": "org",
    "someone/upstream": "external",
    "cjrace/introduction-to-rap": "own",
}

FILES = {
    "cjrace/own-r-package": [
        "R/utils.R",
        "R/plot.R",
        "tests/testthat/test-utils.R",
        "man/plot.Rd",
        "NAMESPACE",
        "README.md",
        "vignettes/intro.Rmd",
    ],
    "example-org/dashboard": [
        "app.R",
        "R/server.R",
        "www/styles.css",
        "src/chart.ts",
        "package-lock.json",
        "data/lookup.csv",
        "scripts/deploy.py",
    ],
    "someone/upstream": ["src/lib.py", "src/cli.py", "docs/index.md", "tests/test_lib.py"],
    "cjrace/introduction-to-rap": ["slides.html", "index.js"],
}


def random_time(rng: random.Random) -> datetime:
    day = CREATED + timedelta(days=rng.randrange((RETRIEVED - CREATED).days - 1))
    weekday_bias = rng.random() < 0.85
    while weekday_bias and day.weekday() >= 5:
        day += timedelta(days=1)
    hour = rng.choice([8, 9, 9, 10, 10, 10, 11, 13, 14, 14, 15, 16, 20, 21])
    return day.replace(hour=hour, minute=rng.randrange(60), second=rng.randrange(60))


def files_for(rng: random.Random, repo: str) -> list[FileChange]:
    names = rng.sample(FILES[repo], k=min(len(FILES[repo]), rng.randint(1, 3)))
    return [
        FileChange(filename=n, additions=rng.randint(1, 120), deletions=rng.randint(0, 40))
        for n in sorted(names)
    ]


def sample_snapshot() -> Snapshot:
    rng = random.Random(42)
    calendar = {}
    day = date(2023, 3, 12)
    while day <= RETRIEVED.date():
        count = 0 if rng.random() < 0.3 else rng.randint(1, 12)
        calendar[day] = count
        day += timedelta(days=1)

    commits = []
    for index in range(160):
        repo = rng.choice(list(FILES))
        commits.append(
            Commit(
                repo=repo,
                sha=f"c{index:039d}",
                authored_at=random_time(rng),
                files=None if repo == "example-org/secret-tool" else files_for(rng, repo),
            )
        )
    for index in range(6):
        commits.append(
            Commit(
                repo="example-org/secret-tool",
                sha=f"s{index:039d}",
                authored_at=random_time(rng),
                files=None,
            )
        )

    pull_requests = []
    for number in range(1, 41):
        repo = rng.choice(["cjrace/own-r-package", "example-org/dashboard", "someone/upstream"])
        created = random_time(rng)
        merged = created + timedelta(hours=rng.randint(1, 72)) if rng.random() < 0.8 else None
        pr_commits = [
            PullRequestCommit(
                sha=f"p{number:03d}{i:036d}",
                authored_at=created - timedelta(minutes=30 * (i + 1)),
                author_login="cjrace",
            )
            for i in range(rng.randint(1, 3))
        ]
        squash_sha = f"q{number:039d}" if merged else None
        pull_requests.append(
            PullRequest(
                repo=repo,
                number=number,
                created_at=created,
                merged_at=merged,
                merge_commit_sha=squash_sha,
                commits=pr_commits if merged else None,
                files=files_for(rng, repo) if merged else None,
            )
        )
        if merged:
            # The squash commit also appears in the default-branch history.
            commits.append(
                Commit(repo=repo, sha=squash_sha, authored_at=merged, files=files_for(rng, repo))
            )

    reviews = [
        Review(
            repo=rng.choice(["example-org/dashboard", "someone/upstream"]),
            submitted_at=random_time(rng),
        )
        for _ in range(30)
    ]

    return Snapshot(
        account_created=CREATED,
        retrieved_at=RETRIEVED,
        calendar=calendar,
        repositories=REPOS,
        commits=sorted(commits, key=lambda c: (c.authored_at, c.sha)),
        pull_requests=pull_requests,
        reviews=reviews,
        restricted_contributions={2024: 12},
        notes=[RESTRICTED_NOTE],
    )


if __name__ == "__main__":
    build(Path("out"), sample_snapshot(), previous=None)
    print("Sample cards are in out/")
