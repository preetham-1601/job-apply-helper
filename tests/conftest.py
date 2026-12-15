import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jobhelper.profile import load_profile  # noqa: E402


@pytest.fixture
def profile():
    return load_profile(ROOT / "profile.example.yaml")
