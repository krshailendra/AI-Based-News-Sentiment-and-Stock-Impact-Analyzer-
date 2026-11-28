from pathlib import Path

import pytest

from app.db import configure_engine
from app.models import Base

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_db(tmp_path):
    """Every test gets its own SQLite file, so no test touches data/arihant.sqlite."""
    engine = configure_engine(f"sqlite:///{(tmp_path / 'test.sqlite').as_posix()}")
    Base.metadata.create_all(engine)  # test-only; the app uses Alembic
    yield engine
    engine.dispose()


@pytest.fixture
def phase0() -> Path:
    """Real NSE files captured in Phase 0 (not synthetic)."""
    return FIXTURES / "phase0"
