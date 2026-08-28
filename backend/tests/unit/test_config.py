from __future__ import annotations

from pathlib import Path

import pytest

from knowledge_platform.infrastructure.config import Settings


def test_dev_auth_is_rejected_outside_local() -> None:
    settings = Settings(environment="production", dev_auth_enabled=True)
    with pytest.raises(ValueError, match="KP_DEV_AUTH_ENABLED"):
        settings.validate_runtime()


def test_dev_auth_is_allowed_locally() -> None:
    Settings(environment="local", dev_auth_enabled=True).validate_runtime()


def test_secrets_are_not_rendered_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KP_DB_PASSWORD", "hunter2-do-not-log-me")
    settings = Settings()

    rendered = repr(settings.database)
    assert "hunter2-do-not-log-me" not in rendered
    assert "**********" in rendered
    assert "host='localhost'" in rendered  # non-secret fields stay visible

    # The value is still reachable where it is actually needed.
    assert settings.database.password.get_secret_value() == "hunter2-do-not-log-me"


def test_dsn_is_assembled_from_parts() -> None:
    settings = Settings()
    assert settings.database.dsn.startswith("postgresql://knowledge:")
    assert settings.database.dsn.endswith("/knowledge")


def test_environment_variables_override_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KP_DB_PORT", "6543")
    monkeypatch.setenv("KP_EMBEDDING_DIMENSIONS", "768")
    settings = Settings()
    assert settings.database.port == 6543
    assert settings.embedding.dimensions == 768


class TestDotenvReachesNestedGroups:
    """A `.env` file must reach every settings group, not only the top level.

    pydantic-settings resolves the dotenv file per settings class. A nested
    group without its own `env_file` reads real environment variables and
    silently ignores the same key in `.env` -- so `KP_DB_HOST=db.internal` in a
    `.env` would be ignored and the application would connect to localhost,
    with no error anywhere.

    Most of `.env.example` is nested keys, so this covers most of the file.
    """

    @pytest.fixture
    def dotenv(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        env = tmp_path / ".env"
        env.write_text(
            "KP_LOG_LEVEL=debug\n"
            "KP_DB_NAME=from_dotenv\n"
            "KP_S3_BUCKET=from-dotenv-bucket\n"
            "KP_QDRANT_COLLECTION=from_dotenv_collection\n"
            "KP_EMBEDDING_MODEL=from-dotenv-model\n"
            "KP_LLM_MODEL=from-dotenv-llm\n"
        )
        monkeypatch.chdir(tmp_path)
        return env

    def test_the_top_level_reads_it(self, dotenv: Path) -> None:
        assert Settings().log_level == "debug"

    @pytest.mark.parametrize(
        ("group", "field", "expected"),
        [
            ("database", "name", "from_dotenv"),
            ("object_storage", "bucket", "from-dotenv-bucket"),
            ("vector_store", "collection", "from_dotenv_collection"),
            ("embedding", "model", "from-dotenv-model"),
            ("llm", "model", "from-dotenv-llm"),
        ],
    )
    def test_every_nested_group_reads_it(
        self, dotenv: Path, group: str, field: str, expected: str
    ) -> None:
        assert getattr(getattr(Settings(), group), field) == expected

    def test_a_real_environment_variable_still_wins(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Precedence must not invert: the environment beats the file."""
        monkeypatch.setenv("KP_DB_NAME", "from_environment")
        assert Settings().database.name == "from_environment"
