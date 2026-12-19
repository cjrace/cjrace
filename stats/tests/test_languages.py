import pytest

from mystats.sources.github.languages import BULK_LINES, classify, language_color


@pytest.mark.parametrize(
    ("filename", "language"),
    [
        ("R/utils.R", "R"),
        ("analysis.r", "R"),
        ("vignettes/intro.Rmd", "RMarkdown"),
        ("report.qmd", "Quarto"),
        ("src/app.py", "Python"),
        ("web/index.tsx", "TypeScript"),
        ("main.js", "JavaScript"),
        ("www/styles.css", "CSS"),
        ("Dockerfile", "Dockerfile"),
        ("Makefile", "Makefile"),
        ("deploy.ps1", "PowerShell"),
        ("queries/extract.SQL", "SQL"),
        ("lib.rs", "Rust"),
        ("solve.cpp", "C++"),
    ],
)
def test_maps_languages(filename, language):
    assert classify(filename).language == language


@pytest.mark.parametrize(
    ("filename", "reason"),
    [
        ("node_modules/react/index.js", "vendored"),
        ("vendor/lib/x.go", "vendored"),
        ("project_library/library/x/y.R", "vendored"),
        ("renv/library/R-4.4/x.R", "vendored"),
        ("package-lock.json", "generated"),
        ("renv.lock", "generated"),
        ("uv.lock", "generated"),
        ("dist/bundle.js", "generated"),
        ("static/app.min.js", "generated"),
        ("docs/reference/index.html", "generated"),
        ("man/plot.Rd", "generated"),
        ("NAMESPACE", "generated"),
        ("R/RcppExports.R", "generated"),
        ("_freeze/post/execute-results/html.json", "generated"),
        ("report_files/libs/jquery.js", "generated"),
        ("tests/testthat/_snaps/plot.md", "generated"),
        ("README.md", "prose"),
        ("NEWS.md", "prose"),
        ("data/lookup.csv", "data"),
        (".github/workflows/ci.yml", "data"),
        ("pyproject.toml", "data"),
        ("logo.png", "binary"),
        ("analysis.ipynb", "notebook"),
        ("LICENSE", "unknown"),
    ],
)
def test_records_exclusion_reason(filename, reason):
    result = classify(filename)
    assert result.language is None
    assert result.reason == reason
    assert not result.counted


def test_huge_single_file_changes_are_treated_as_bulk():
    assert classify("R/data.R", BULK_LINES + 1).reason == "bulk"
    assert classify("R/data.R", BULK_LINES).language == "R"


def test_windows_paths_are_normalised():
    assert classify("node_modules\\x\\y.js").reason == "vendored"


def test_language_colours():
    assert language_color("R") == "#198CE7"
    assert language_color("Not a language").startswith("#")


def test_huge_data_files_are_excluded_as_data_and_huge_code_as_bulk():
    assert classify("big/export.csv", 90_000).reason == "data"
    assert classify("src/app.py", 6_000).reason == "bulk"
    assert classify("src/app.py", 4_000).language == "Python"
