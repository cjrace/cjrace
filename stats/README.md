# How my profile cards work

This builds the four cards on my [profile](../README.md) from my GitHub history. A [workflow](../.github/workflows/grs.yml) runs it every Sunday and commits the result to `profile/`.

1. [`collect.py`](src/mystats/collect.py) lists my contributions, commits, pull requests and reviews.
2. [`stats.py`](src/mystats/stats.py) turns them into anonymous monthly totals, kept in [`github-history.json`](../profile/data/github-history.json).
3. [`cards.py`](src/mystats/cards.py) draws the cards from those totals.

Private and organisation work is included only as totals. The build stops without writing anything if the full name of any repository it read (`owner/name`) appears in the output.

## What is counted

**Activity**

- **Contributions** are GitHub's own calendar total. Private work is included if that is switched on in my profile settings.
- **Commits** are those on default branches plus those inside my merged pull requests. The commit added by a squash merge is left out, as the commits it combines are already counted. This is usually higher than GitHub's count, because a squash merge leaves only one commit on the default branch.
- **Reviews** are counted once for each pull request, as GitHub does.
- **Last 12 months** is this month and the 11 before it.
- **Repositories contributed to** are those with a commit, pull request or review from me.

**Languages**

- The measure is lines added plus lines deleted, in my merged pull requests and in commits made outside one. Work that appears in both is counted once, and merge commits are skipped.
- Data, text, images, notebooks, lockfiles, and generated or vendored files are left out. So is any code file with over 5,000 changed lines, which is almost always generated. That is most of the lines I change, mainly large CSV files, so the card shows the share excluded. The rules are in [`languages.py`](src/mystats/languages.py) and [`languages.json`](src/mystats/languages.json).
- Work I can no longer read is reported as unclassified, not guessed.
- Repositories listed in [`config.py`](src/mystats/config.py) count as activity but not in languages.

**Habits** use the times of commits, pull requests and reviews, in UK time.

**Records**

- **Favourite month** has the highest average contributions a day across all years, so short and part months are treated fairly.
- **Most collaborative year** counts pull requests and reviews in repositories I don't own.

## Limits

- Private work is included if the token can read it. Otherwise it only counts towards contributions.
- Commits outside a pull request are only seen on default branches. If they arrive there after the month they were written in has ended, their lines are not counted.
- A commit is missed if its pull request takes more than about a year to merge.
- A merged pull request's lines are all credited to me, even if someone else helped.
- GitHub lists at most 100 repositories a year for commits, 300 files for a commit, and 250 commits and 3,000 files for a pull request.

## The history file

Counts for a month or year can go up but never down. They can go up after it ends when a pull request merges later, because the commits on its branch only become visible then. They never go down, so figures survive if I lose access to a repository, and the weekly run keeps counts from a run by hand that could read more. The exception is repositories contributed to in the last 12 months, which is worked out afresh each time. The longest streak and busiest day never go down either. Lines changed are fixed once the month has ended, so each run only reads the files of recent work.

Changing what is counted therefore does not fully apply to finished months and years. To recalculate everything, increase `METHODOLOGY_VERSION` in [`history.py`](src/mystats/history.py). The next run then makes thousands of requests, and loses detail for repositories I can no longer read.

## Working on it

Run these from this folder. They don't need a token.

```bash
uv sync
uv run pytest
uv run ruff check
uv run ruff format
uv run python tests/sample_data.py   # draws sample cards into out/
```

To build the real cards, set `GITHUB_TOKEN` and run this from the repository root. Add `-v` to see progress and full errors, which can include private names.

```bash
uv run --project stats mystats --out profile/
```

## The token

The workflow reads GitHub with a fine-grained personal access token, saved as the `PROFILE_STATS_PAT` repository secret. It needs:

- **Resource owner:** `cjrace`
- **Repository access:** all repositories
- **Permissions:** `Contents` and `Pull requests`, both read-only

That covers all public repositories and my own private ones. A fine-grained token only works for one owner, so new work in private repositories that belong to an organisation or someone else only counts towards contributions. To include it, run the tool by hand with a token that can read those repositories. To include its languages too, do that on or after the 1st of the next month and before that month's first Sunday run. The run prints a note if it could not read something.
