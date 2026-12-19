"""Generate the synthetic GitHub snapshot used by tests and the fixtures build.

Run with ``uv run python tests/fixtures/make_snapshot.py``. The output is
deterministic. It contains no real data: repository names are invented, and
``secret-tool-sentinel`` is a private repository name that must never appear in
any public output.
"""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from mystats.core.models import Coverage
from mystats.sources.github.models import (
    CalendarDay,
    Commit,
    FileChange,
    GitHubSnapshot,
    PullRequest,
    PullRequestCommit,
    Repository,
    Review,
)

OUT = Path(__file__).parent / "github" / "snapshot.json"
CREATED = datetime(2023, 3, 15, 10, 0, tzinfo=UTC)
RETRIEVED = datetime(2025, 6, 15, 0, 0, tzinfo=UTC)

REPOS = {
    "cjrace/own-r-package": Repository(name_with_owner="cjrace/own-r-package", owner_type="own"),
    "example-org/dashboard": Repository(name_with_owner="example-org/dashboard", owner_type="org"),
    "example-org/secret-tool-sentinel": Repository(
        name_with_owner="example-org/secret-tool-sentinel", owner_type="org", is_private=True
    ),
    "someone/upstream": Repository(
        name_with_owner="someone/upstream", owner_type="external", is_fork=False
    ),
    "cjrace/introduction-to-rap": Repository(
        name_with_owner="cjrace/introduction-to-rap", owner_type="own"
    ),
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


def build() -> GitHubSnapshot:
    rng = random.Random(42)
    coverage = Coverage(
        source="github", retrieved_at=RETRIEVED, window_start=CREATED, window_end=RETRIEVED
    )
    calendar = []
    day = date(2023, 3, 12)
    while day <= RETRIEVED.date():
        count = 0 if rng.random() < 0.3 else rng.randint(1, 12)
        calendar.append(CalendarDay(date=day, count=count))
        day += timedelta(days=1)

    commits = []
    for index in range(160):
        repo = rng.choice(list(FILES))
        commits.append(
            Commit(
                repo=repo,
                sha=f"c{index:039d}",
                authored_at=random_time(rng),
                files=None if repo == "example-org/secret-tool-sentinel" else files_for(rng, repo),
            )
        )
    for index in range(6):
        commits.append(
            Commit(
                repo="example-org/secret-tool-sentinel",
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
            pr_number=100 + i,
            submitted_at=random_time(rng),
        )
        for i in range(30)
    ]

    coverage.add("inaccessible_repositories", 0)
    coverage.note(
        "Some contributions were to private repositories this token cannot read; "
        "they count towards totals but not languages or habits."
    )
    return GitHubSnapshot(
        username="cjrace",
        account_created=CREATED,
        retrieved_at=RETRIEVED,
        calendar=calendar,
        repositories=REPOS,
        commits=sorted(commits, key=lambda c: (c.authored_at, c.sha)),
        pull_requests=pull_requests,
        reviews=reviews,
        restricted_contributions={2024: 12},
        coverage=coverage,
    )


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build().model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {OUT}")
