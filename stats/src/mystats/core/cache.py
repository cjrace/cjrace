"""On-disk cache for immutable API responses.

Only cache responses that can never change (for example commit details looked up
by SHA, or the files of a merged pull request). Losing the cache only makes the
next run slower.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any


class ResponseCache:
    """Gzipped JSON files stored under ``directory/namespace/ab/<hash>.json.gz``.

    Pass ``directory=None`` to disable caching.
    """

    def __init__(self, directory: Path | str | None) -> None:
        self.directory = Path(directory) if directory else None
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(*parts: object) -> str:
        return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()

    def _path(self, namespace: str, key: str) -> Path:
        assert self.directory is not None
        return self.directory / namespace / key[:2] / f"{key}.json.gz"

    def get(self, namespace: str, key: str) -> Any | None:
        if self.directory is None:
            return None
        path = self._path(namespace, key)
        if not path.exists():
            self.misses += 1
            return None
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                value = json.load(fh)
        except (OSError, ValueError):
            self.misses += 1
            return None
        self.hits += 1
        return value

    def set(self, namespace: str, key: str, value: Any) -> None:
        if self.directory is None:
            return
        path = self._path(namespace, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            json.dump(value, fh, separators=(",", ":"))
        tmp.replace(path)
