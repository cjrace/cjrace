from pathlib import Path

import pytest

from mystats.core.config import Settings
from mystats.sources.github.collect import load_snapshot

FIXTURES = Path(__file__).parent / "fixtures"
SNAPSHOT = FIXTURES / "github" / "snapshot.json"
PRIVATE_NAMES = ("secret-tool-sentinel", "example-org", "own-r-package", "someone/upstream")


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
def snapshot():
    return load_snapshot(SNAPSHOT)
