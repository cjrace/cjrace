import pytest
from sample_data import sample_snapshot


@pytest.fixture
def snapshot():
    return sample_snapshot()
