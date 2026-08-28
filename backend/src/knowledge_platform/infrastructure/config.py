"""Typed application configuration.

Every value is read from the environment exactly once at startup and validated
eagerly, so a misconfigured deployment fails immediately at boot instead of
failing on the first request that happens to need the bad value.

Secrets are typed as `SecretStr`, whose repr is redacted. That makes it hard to
leak a password into a log line or a trace attribute by accident.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def _group(prefix: str) -> SettingsConfigDict:
    """Config for a nested settings group.

    `env_file` has to be repeated on every group. pydantic-settings resolves the
    dotenv file per settings class, not once for the tree, so a group without it
    reads real environment variables and silently ignores the same key in
    `.env` -- which is most of `.env.example`.

    `extra="ignore"` follows from that: each group now reads the whole file and
    must tolerate the keys belonging to the others.
    """
    return SettingsConfigDict(env_prefix=prefix, env_file=".env", extra="ignore")


class DatabaseSettings(BaseSettings):
    model_config = _group("KP_DB_")

    host: str = "localhost"
    port: int = 5432
    name: str = "knowledge"

    # Owner role. Holds DDL rights and is used only to run migrations.
    # Typically a superuser, which means row-level security does NOT apply to
    # it — one more reason the application never connects with it.
    user: str = "knowledge"
    password: SecretStr = SecretStr("knowledge")

    # Least-privilege runtime role. DML only, and an ordinary role, so the
    # row-level security policies in migration 0006 actually apply to it.
    app_user: str = "knowledge_app"
    app_password: SecretStr = SecretStr("knowledge_app")

    # Pool bounds. Postgres allocates a backend process per connection, so an
    # unbounded pool multiplied by replicas is a reliable way to exhaust the
    # server's max_connections.
    pool_min_size: int = 2
    pool_max_size: int = 10

    @property
    def dsn(self) -> str:
        """Owner connection. Migrations only."""
        return self._dsn(self.user, self.password)

    @property
    def app_dsn(self) -> str:
        """Runtime connection. Everything the application does."""
        return self._dsn(self.app_user, self.app_password)

    def _dsn(self, user: str, password: SecretStr) -> str:
        return (
            f"postgresql://{user}:{quote_plus(password.get_secret_value())}"
            f"@{self.host}:{self.port}/{self.name}"
        )


class ObjectStorageSettings(BaseSettings):
    """S3-compatible storage. MinIO locally, AWS S3 or equivalent in production.

    Only standard S3 semantics are used, so the two are interchangeable.
    """

    model_config = _group("KP_S3_")

    endpoint_url: str | None = "http://localhost:9000"
    region: str = "us-east-1"
    bucket: str = "knowledge-documents"
    access_key_id: SecretStr = SecretStr("minioadmin")
    secret_access_key: SecretStr = SecretStr("minioadmin")

    # MinIO requires path-style addressing; AWS S3 accepts it.
    use_path_style: bool = True


class VectorStoreSettings(BaseSettings):
    model_config = _group("KP_QDRANT_")

    url: str = "http://localhost:6333"
    api_key: SecretStr | None = None
    collection: str = "knowledge_chunks"

    # Bounded, so a hung index surfaces as a slow request rather than a request
    # that never returns and a connection that is never released.
    timeout_seconds: float = 15.0


class EmbeddingSettings(BaseSettings):
    """Embedding provider, reached over an OpenAI-compatible HTTP interface.

    `model` and `dimensions` are persisted alongside every stored vector.
    Vectors produced by different models are not comparable, so a change here
    requires a re-embedding migration rather than a restart.
    """

    model_config = _group("KP_EMBEDDING_")

    base_url: str = "http://localhost:8080/v1"
    model: str = "BAAI/bge-small-en-v1.5"
    dimensions: int = 384
    api_key: SecretStr | None = None
    timeout_seconds: float = 30.0

    # Inputs per request. Servers cap this -- TEI reports `max_client_batch_size`
    # -- and exceeding it is a rejected request rather than a slower one.
    batch_size: int = 32

    # The model's hard input bound. Text above it is rejected or truncated by
    # the server depending on its configuration; either way the number belongs
    # in configuration so the platform can reason about it rather than
    # discovering it from a 413.
    max_input_tokens: int = 512

    # Several model families expect an instruction prefix on the query and none
    # on the passage. bge-small-en-v1.5 is one: its retrieval instruction is
    # applied to the query only, and applying it to passages measurably hurts.
    query_prefix: str = "Represent this sentence for searching relevant passages: "
    document_prefix: str = ""


class LlmSettings(BaseSettings):
    model_config = _group("KP_LLM_")

    base_url: str = "http://localhost:11434/v1"
    model: str = "qwen2.5:7b-instruct"
    api_key: SecretStr | None = None
    timeout_seconds: float = 120.0
    max_output_tokens: int = 1024
    temperature: float = 0.1


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="KP_",
        env_nested_delimiter="__",
        env_file=".env",
        extra="ignore",
    )

    environment: Literal["local", "test", "staging", "production"] = "local"
    service_name: str = "knowledge-platform"
    version: str = "0.1.0"
    git_sha: str = "unknown"

    host: str = "0.0.0.0"  # noqa: S104 - binding all interfaces is required in containers
    port: int = 8000

    log_level: Literal["debug", "info", "warning", "error"] = "info"
    log_format: Literal["json", "console"] = "json"

    # Development-only authentication bypass. Guarded at startup so it can never
    # be switched on outside a local environment.
    dev_auth_enabled: bool = False
    dev_auth_tenant_id: str = "00000000-0000-0000-0000-000000000001"
    dev_auth_subject: str = "dev@localhost"

    # Upper bound on a single request's server-side work. Without a deadline a
    # slow dependency turns into unbounded queue growth.
    request_timeout_seconds: float = 60.0

    # Rejected before the body is read, so an oversized upload costs no memory.
    max_upload_bytes: int = 32 * 1024 * 1024

    # Identifiers `make bootstrap` seeds. Local and test only.
    bootstrap_tenant_slug: str = "acme"
    bootstrap_tenant_name: str = "Acme Corporation"
    bootstrap_knowledge_base_slug: str = "handbook"

    # Signs pagination cursors. A cursor is a position, and an unsigned one
    # could be crafted to point inside another tenant, so this must be a real
    # secret in any deployed environment.
    cursor_signing_secret: SecretStr = SecretStr("dev-cursor-signing-secret-change-me")

    # Applied at startup in local and test environments. Deployed environments
    # run migrations as a separate step so a rollout cannot half-migrate.
    migrate_on_startup: bool = False

    # Browser origins permitted to read API responses. An exact list, never a
    # wildcard: the API is credentialed, so a reflected origin would let any
    # site read a signed-in user's data.
    cors_allowed_origins: tuple[str, ...] = ("http://localhost:3000", "http://127.0.0.1:3000")

    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    object_storage: ObjectStorageSettings = Field(default_factory=ObjectStorageSettings)
    vector_store: VectorStoreSettings = Field(default_factory=VectorStoreSettings)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    llm: LlmSettings = Field(default_factory=LlmSettings)

    def validate_runtime(self) -> None:
        """Reject configurations that are individually valid but jointly unsafe."""
        if self.dev_auth_enabled and self.environment != "local":
            raise ValueError("KP_DEV_AUTH_ENABLED must be false outside the local environment")

        if any(origin == "*" for origin in self.cors_allowed_origins):
            raise ValueError("KP_CORS_ALLOWED_ORIGINS must list exact origins, not '*'")

        if self.database.user == self.database.app_user:
            raise ValueError(
                "KP_DB_USER and KP_DB_APP_USER must differ: the owner role bypasses "
                "row-level security, so the application must not connect with it"
            )

        if self.environment not in (
            "local",
            "test",
        ) and self.cursor_signing_secret.get_secret_value().startswith("dev-"):
            raise ValueError(
                "KP_CURSOR_SIGNING_SECRET still holds its development default; a "
                "predictable secret lets a client forge a cursor into another tenant"
            )

        if self.migrate_on_startup and self.environment not in ("local", "test"):
            raise ValueError(
                "KP_MIGRATE_ON_STARTUP must be false outside local and test: a rollout "
                "must not have several replicas racing to migrate"
            )


def migrations_directory() -> Path:
    """Location of the SQL migration files.

    Resolved from this module rather than the working directory, so the runner
    works the same from a shell, a test and a container.
    """
    return Path(__file__).resolve().parents[3] / "migrations"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton.

    Cached so that configuration is read and validated once. Tests clear the
    cache with `get_settings.cache_clear()` to install different values.
    """
    settings = Settings()
    settings.validate_runtime()
    return settings
