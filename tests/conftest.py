import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "samples"))

from essay_text import ESSAY  # noqa: E402

from plagcheck.extract import extract  # noqa: E402

SOURCES = ROOT / "samples" / "sources"


@pytest.fixture
def essay_text() -> str:
    return ESSAY


@pytest.fixture
def sources():
    return [extract(p) for p in sorted(SOURCES.glob("*.txt"))]
