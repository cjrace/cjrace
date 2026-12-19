"""Classify changed files by programming language, with recorded exclusions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import PurePosixPath

# A single file change larger than this is almost always generated or data.
BULK_LINES = 5000

VENDORED_DIRS = {
    "node_modules",
    "vendor",
    "bower_components",
    "third_party",
    "third-party",
    ".yarn",
    "packrat",
    "project_library",
    "site-packages",
    ".venv",
    "venv",
}

GENERATED_DIRS = {
    "dist",
    "build",
    "_site",
    "_freeze",
    ".quarto",
    "docs",
    "_snaps",
    "__snapshots__",
    "htmlcov",
    ".next",
}

LOCKFILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "bun.lockb",
    "renv.lock",
    "poetry.lock",
    "uv.lock",
    "pipfile.lock",
    "cargo.lock",
    "gemfile.lock",
    "composer.lock",
    "go.sum",
    "npm-shrinkwrap.json",
}

GENERATED_FILES = {
    "namespace",  # roxygen2
    "rcppexports.r",
    "rcppexports.cpp",
    "description",  # R package metadata
}

GENERATED_SUFFIXES = (".min.js", ".min.css", ".js.map", ".css.map", ".d.ts.map", ".snap")


@dataclass(frozen=True)
class Classification:
    language: str | None
    reason: str | None = None  # why a file was excluded, if it was

    @property
    def counted(self) -> bool:
        return self.language is not None


@dataclass(frozen=True)
class LanguageTable:
    by_extension: dict[str, str]
    by_filename: dict[str, str]
    colors: dict[str, str]
    excluded_extensions: dict[str, str]


@cache
def language_table() -> LanguageTable:
    raw = json.loads(
        resources.files("mystats.sources.github")
        .joinpath("data/languages.json")
        .read_text(encoding="utf-8")
    )
    by_extension: dict[str, str] = {}
    by_filename: dict[str, str] = {}
    colors: dict[str, str] = {}
    for name, spec in raw["languages"].items():
        colors[name] = spec["color"]
        for ext in spec.get("extensions", []):
            by_extension[ext.lower()] = name
        for filename in spec.get("filenames", []):
            by_filename[filename.lower()] = name
    excluded = {
        ext.lower(): reason
        for reason, extensions in raw["excluded_extensions"].items()
        for ext in extensions
    }
    return LanguageTable(by_extension, by_filename, colors, excluded)


def language_color(language: str) -> str:
    return language_table().colors.get(language, "#8f9cb3")


def classify(filename: str, lines_changed: int = 0) -> Classification:
    path = PurePosixPath(filename.replace("\\", "/"))
    name = path.name.lower()
    dirs = {part.lower() for part in path.parts[:-1]}

    if dirs & VENDORED_DIRS or "renv/library" in filename.lower():
        return Classification(None, "vendored")
    if name in LOCKFILES:
        return Classification(None, "generated")
    if dirs & GENERATED_DIRS or any(part.endswith("_files") for part in dirs):
        return Classification(None, "generated")
    if name in GENERATED_FILES or name.endswith(GENERATED_SUFFIXES):
        return Classification(None, "generated")
    if path.parts[:1] == ("man",) and name.endswith(".rd"):
        return Classification(None, "generated")
    table = language_table()
    suffix = path.suffix.lower()
    if name in table.by_filename:
        language = table.by_filename[name]
    elif suffix in table.excluded_extensions:
        return Classification(None, table.excluded_extensions[suffix])
    elif suffix in table.by_extension:
        language = table.by_extension[suffix]
    else:
        return Classification(None, "unknown")
    # Only code-like files can be "bulk": data files are already excluded above,
    # so the excluded share is not mislabelled.
    if lines_changed > BULK_LINES:
        return Classification(None, "bulk")
    return Classification(language)
