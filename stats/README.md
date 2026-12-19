# mystats

Builds the cards on my [profile README](../README.md) from my GitHub history. See [METHODOLOGY.md](METHODOLOGY.md) for exactly what is counted.

| Card | File | Shows |
|---|---|---|
| Activity | `stats.svg` | Contributions, commits, PRs opened and merged, reviews, repositories |
| Languages | `top-langs.svg` | Languages weighted by the lines I changed |
| Coding habits | `habits.svg` | Weekday by hour heatmap in UK time |
| Personal records | `records.svg` | Streaks, busiest and favourite months, most collaborative year |

The [workflow](../.github/workflows/grs.yml) runs weekly and writes the cards and `data/github-history.json` to `profile/`. Private and organisation work appears only as anonymous totals.

## History and first run

Each run reads only recent detail and takes older months from `profile/data/github-history.json`. Without that file, or after `METHODOLOGY_VERSION` changes, a run reads everything, which takes thousands of API requests. To do that once on your own machine, set `GITHUB_TOKEN` to the same read-only token the workflow uses, run this from the repository root, then commit `profile/`:

```bash
uv run --project stats mystats github build --out profile/
```

## Development

Run these from this folder. Nothing here needs a token.

```bash
uv sync
uv run pytest
uv run ruff check
uv run ruff format
uv run mystats github build --source fixtures --fixture tests/fixtures/github/snapshot.json --out out/
```

- Regenerate the fixture with `uv run python tests/fixtures/make_snapshot.py`.
- `--save-snapshot` writes repository names and file paths. Only save it under `out/`, and never publish it.

Settings are read from the environment (`GITHUB_TOKEN`, `MYSTATS_USERNAME`, `MYSTATS_CACHE_DIR`, `MYSTATS_DENYLIST`) or a `mystats.toml` in the working directory. Excluded repositories are listed in [`config.py`](src/mystats/core/config.py).
