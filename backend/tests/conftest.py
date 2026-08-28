from __future__ import annotations

from pathlib import Path

import pytest

from knowledge_platform.infrastructure.config import Settings, get_settings
from knowledge_platform.infrastructure.logging import configure_logging


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> None:
    """Settings are cached process-wide; clear so each test sees a clean read."""
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="test", log_format="console", log_level="warning")


@pytest.fixture(autouse=True)
def _quiet_logs() -> None:
    configure_logging(level="warning", fmt="console")


_INTEGRATION_DIR = Path(__file__).parent / "integration"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark everything under tests/integration as an integration test.

    Done during collection, because `-m integration` filters at collection
    time: a marker added by an autouse fixture arrives after selection and the
    filter matches nothing.

    The hook lives in the root conftest and filters by path. A hook in the
    integration package would still receive every collected item, and would
    mark the unit tests too.
    """
    for item in items:
        if _INTEGRATION_DIR in Path(item.path).parents:
            item.add_marker(pytest.mark.integration)
