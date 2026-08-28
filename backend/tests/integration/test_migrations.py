"""The migration runner's safety properties, against a real database."""

from __future__ import annotations

import psycopg
import pytest

from knowledge_platform.infrastructure import migrations
from knowledge_platform.infrastructure.config import Settings, migrations_directory


def test_migrations_are_discovered_in_order() -> None:
    found = migrations.discover(migrations_directory())
    assert [m.version for m in found] == sorted(m.version for m in found)
    assert found[0].version == 1


def test_applying_twice_is_a_no_op(migrated_database: Settings) -> None:
    """Every replica may run this at startup, so it must be idempotent."""
    applied = migrations.apply_all(migrated_database.database.dsn, migrations_directory())
    assert applied == []


def test_editing_an_applied_migration_is_refused(
    migrated_database: Settings, tmp_path: object
) -> None:
    """Applied migrations are immutable.

    Editing one leaves every environment that already ran it permanently out of
    step with the file, and nothing downstream would ever notice.
    """
    original = migrations.discover(migrations_directory())[0]
    tampered = migrations.Migration(
        version=original.version,
        name=original.name,
        path=original.path,
        sql=original.sql + "\n-- an innocent-looking edit\n",
    )
    assert tampered.checksum != original.checksum

    recorded = {original.version: (original.name, original.checksum)}
    with pytest.raises(RuntimeError, match="immutable"):
        migrations._verify_checksums([tampered], recorded)


def test_every_migration_is_recorded_with_its_checksum(migrated_database: Settings) -> None:
    with psycopg.connect(migrated_database.database.dsn) as conn:
        rows = conn.execute(
            "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
        ).fetchall()

    on_disk = migrations.discover(migrations_directory())
    assert len(rows) == len(on_disk)
    for row, migration in zip(rows, on_disk, strict=True):
        assert row[0] == migration.version
        assert row[2] == migration.checksum


def test_provisioning_the_app_role_is_idempotent(migrated_database: Settings) -> None:
    for _ in range(2):
        migrations.provision_app_role(
            migrated_database.database.dsn,
            role=migrated_database.database.app_user,
            password=migrated_database.database.app_password.get_secret_value(),
        )


def test_provisioning_an_unknown_role_fails_loudly(migrated_database: Settings) -> None:
    with pytest.raises(RuntimeError, match="does not exist"):
        migrations.provision_app_role(
            migrated_database.database.dsn, role="no_such_role", password="irrelevant"
        )


def test_current_version_matches_the_latest_file(migrated_database: Settings) -> None:
    latest = migrations.discover(migrations_directory())[-1].version
    assert migrations.current_version(migrated_database.database.dsn) == latest
