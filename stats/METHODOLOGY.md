# Methodology

This explains how the GitHub profile cards are calculated, what they cover and where they fall short. The methodology version is recorded in `github-history.json`. Changing it rebuilds the history.

## Sources

Each weekly run recalculates statistics from the GitHub API with a read-only token:

| Data | Endpoint | Used for |
|---|---|---|
| Contribution calendar (daily totals) | GraphQL `contributionsCollection`, one call per calendar year | Contributions, streaks, busiest and favourite months |
| Repositories with commit contributions | GraphQL `commitContributionsByRepository` | Which repositories to read commits from |
| Pull requests opened, with created and merged times | GraphQL `pullRequestContributions` | PR counts, collaboration, languages |
| Code reviews, with submitted time | GraphQL `pullRequestReviewContributions` | Review counts, collaboration, habits |
| Commits authored by me on each repository's default branch | REST `GET /repos/{repo}/commits?author=` | Commit counts, habits, languages |
| Files changed in each commit and merged PR | REST commit and PR files endpoints | Languages |

Every run lists all commits, pull requests and reviews. Detail is only read where it can still change the result:

- **Changed files**, from the start of the month of the last run. Earlier months are final in the history file.
- **Commits inside pull requests**, from the start of the year of the last run, or 12 months back if that is earlier.

A run with no history file, or after a methodology change, reads everything. Local runs also cache details that never change. The weekly workflow keeps no cache, because it could expose private file paths.

## Contribution-weighted languages

The old card measured the bytes of each language stored in repositories I own. The new card measures the code I changed, wherever I changed it.

1. **Units of work.** Each merged pull request I authored is one unit, measured by its file diff. Each commit I authored on a default branch is a unit unless it is already part of a merged PR.
2. **Deduplication.** A direct commit is dropped from the language counts when:
   - its SHA is one of the PR's commits
   - it is the PR's merge or squash commit
   - it has the same author timestamp as one of the PR's commits (rebase merges rewrite SHAs but keep author dates)

   Merge commits (more than one parent) are always skipped.
3. **Classification.** Each changed file is classified by extension or filename using a curated subset of [github-linguist](https://github.com/github-linguist/linguist) names and colours ([`languages.json`](src/mystats/sources/github/data/languages.json)).
4. **Exclusions.** These lines are counted as excluded rather than given to a language:
   - vendored: `node_modules/`, `vendor/`, `renv/library/`, virtual environments
   - generated: lockfiles, `dist/`, `build/`, `docs/` (pkgdown), `_site/`, `_freeze/`, `*_files/`, minified files, `man/*.Rd`, `NAMESPACE`, `RcppExports`, test snapshots
   - prose: Markdown, reStructuredText, text
   - data and config: CSV, JSON, YAML, TOML and similar
   - binary: images, fonts, archives, documents
   - notebooks: `.ipynb`, because stored outputs swamp the code
   - bulk: any code-like file change over 5,000 lines (data files are excluded as data first)
   - unknown extensions
5. **Measure.** Lines changed per language is additions plus deletions, summed across units.
6. **Unclassified work.** If the files of a commit or PR cannot be read, the unit is counted as *unclassified*. It is never given the repository's overall language mix. Private contributions that GitHub reports only as a count (`restrictedContributionsCount`) are also unclassified.

The card footer shows the share of contribution units that could be classified.

Presentation and training repositories listed in `excluded_repos` (see [`config.py`](src/mystats/core/config.py)) still count towards activity totals. They are left out of languages.

## Activity statistics

- **Contributions**: GitHub's calendar total, which includes private contributions when "Include private contributions on my profile" is turned on.
- **Commits**: distinct commits I authored, both default-branch commits and commits in my merged PRs. Rebased duplicates are removed. This is usually higher than GitHub's own count, because a squash merge leaves only one commit on the default branch while the commits on the PR branch are still counted here.
- **Last 12 months**: the current month plus the 11 before it.
- **Repositories contributed to**: distinct repositories with a commit, PR or review from me. The all-time figure never decreases, so a repository I can no longer see is still counted.

## Coding habits

- Built only from timestamped events: commit author times, PR creation times and review submission times. These are converted to `Europe/London` with the IANA time zone database, so British Summer Time is handled correctly. The repeated hour when the clocks go back is counted under 01:00 both times.
- Daily calendar totals are never spread into hours.
- Author times are set by the committer's machine, so a commit made with a wrong clock lands in the wrong slot.

## Personal records

- **Longest streak**: the longest run of consecutive calendar days with at least one contribution.
- **Busiest month**: the calendar month with the most contributions.
- **Busiest single day**: the calendar date with the most contributions. Ties go to the earliest date.
- **Favourite month**: each year's month is converted to contributions per day it was observed, and these rates are averaged across years. Month length, the part-month when the account was created and the current part-month do not bias the result.
- **Most collaborative year**: PRs opened plus reviews submitted in repositories I don't own.
- **Most active year**: total calendar contributions.

## History file

`profile/data/github-history.json` keeps monthly and yearly aggregates only: no repository names, file paths or daily data. A month or year that had already ended when the file was last written is never rewritten. Language detail for repositories I later lose access to (for example after leaving an organisation) is therefore preserved. The current month is recalculated every run.

Because finished months are final, changing how past months are calculated does not alter them. This includes editing `excluded_repos`, the language classifier or any other rule. To apply such a change to the whole history, increase `METHODOLOGY_VERSION` in [`history.py`](src/mystats/processing/history.py). The next run then rebuilds the file from what the token can still read, so language detail for repositories you have lost access to is dropped. Do this deliberately, and mention it in the commit message.

## Known limitations

- Only default branches are read for direct commits. Work merged by pull request is captured through the PR.
- A merged PR's lines are all attributed to me, even if a co-author contributed commits.
- Commits and PRs to private organisation repositories that the token cannot read are unclassified.
- GitHub limits `commitContributionsByRepository` to 100 repositories a year. Response file lists are capped (300 files per commit, 3,000 per PR). Files beyond a cap are not counted.
- Contributions made before an email address was linked to the account are not attributed to it by GitHub.
