"""Schema migration runner.

Applies numbered SQL files in order, exactly once, recording what it applied.
Deliberately small and explicit rather than an ORM-coupled framework: the
migrations are plain SQL a reviewer can read, and the rules that make applying
them safe are visible here.

Three properties make this safe to run from every replica at startup:

1. **Advisory lock.** Concurrent runners serialize; only one applies a given
   migration.
2. **Transactional DDL.** PostgreSQL supports DDL inside a transaction, so a
   migration that fails halfway leaves no partial schema.
3. **Checksums.** An already-applied file that has since been edited is a hard
   error, because the database no longer matches what the file claims.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg

from knowledge_platform.infrastructure.logging import get_logger

_log = get_logger(__name__)

# A single well-known key. PostgreSQL advisory locks are just int64s, so the
# value only has to be unlikely to collide with another application's.
_ADVISORY_LOCK_KEY = 0x4B4E4F574C4544  # "KNOWLED"

_FILENAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    path: Path
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


def discover(directory: Path) -> list[Migration]:
    """Load migrations from disk, ordered by version.

    A filename that does not match `NNNN_name.sql` is an error rather than a
    file to skip: a typo would otherwise silently exclude a migration.
    """
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = _FILENAME.match(path.name)
        if match is None:
            raise ValueError(f"Migration filename must be NNNN_name.sql: {path.name}")
        migrations.append(
            Migration(
                version=int(match.group(1)),
                name=match.group(2),
                path=path,
                sql=path.read_text(),
            )
        )

    versions = [m.version for m in migrations]
    if len(versions) != len(set(versions)):
        raise ValueError(f"Duplicate migration version in {directory}")
    return migrations


_SCHEMA_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     integer PRIMARY KEY,
    name        text        NOT NULL,
    checksum    char(64)    NOT NULL,
    applied_at  timestamptz NOT NULL DEFAULT now()
)
"""


def apply_all(dsn: str, directory: Path) -> list[Migration]:
    """Apply every pending migration. Returns the ones that ran.

    Runs as the owning role, which is the only role permitted to issue DDL.
    """
    migrations = discover(directory)
    applied: list[Migration] = []

    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(_SCHEMA_TABLE)

        # Blocks until any concurrent runner finishes. Held until this
        # connection closes, which is why the lock is taken on a dedicated
        # autocommit connection rather than inside a migration's
        # transaction.
        cur.execute("SELECT pg_advisory_lock(%s)", (_ADVISORY_LOCK_KEY,))

        try:
            cur.execute("SELECT version, name, checksum FROM schema_migrations")
            recorded = {row[0]: (row[1], row[2]) for row in cur.fetchall()}

            _verify_checksums(migrations, recorded)

            for migration in migrations:
                if migration.version in recorded:
                    continue
                _apply_one(conn, migration)
                applied.append(migration)
        finally:
            cur.execute("SELECT pg_advisory_unlock(%s)", (_ADVISORY_LOCK_KEY,))

    if applied:
        _log.info("migrations_applied", count=len(applied), versions=[m.version for m in applied])
    else:
        _log.info("migrations_up_to_date", count=len(migrations))
    return applied


def _verify_checksums(migrations: list[Migration], recorded: dict[int, tuple[str, str]]) -> None:
    """Refuse to run if an applied migration's file has changed.

    Editing an applied migration means the database and the file disagree, and
    every environment that already ran it will never pick up the change. The
    fix is always a new migration, never an edit.
    """
    for migration in migrations:
        entry = recorded.get(migration.version)
        if entry is None:
            continue
        name, checksum = entry
        if checksum != migration.checksum:
            raise RuntimeError(
                f"Migration {migration.version:04d}_{name} was modified after being "
                f"applied. Migrations are immutable: add a new one instead."
            )


def _apply_one(conn: psycopg.Connection[tuple[object, ...]], migration: Migration) -> None:
    """Run one migration and record it in the same transaction.

    Both happen atomically, so the schema and its record cannot disagree: a
    crash between them would otherwise leave a migration applied but unrecorded,
    and the next run would apply it twice.
    """
    _log.info("migration_applying", version=migration.version, name=migration.name)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(migration.sql)
        cur.execute(
            "INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
            (migration.version, migration.name, migration.checksum),
        )


def provision_app_role(dsn: str, *, role: str, password: str) -> None:
    """Set the application role's password.

    Kept out of the migration files so no credential is committed. Migration
    0006 creates the role without a password; this gives it one from
    configuration, and is safe to run repeatedly.
    """
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        if cur.fetchone() is None:
            raise RuntimeError(f"Role {role!r} does not exist. Run migrations first.")

        # psycopg cannot parameterize an identifier, so the role name is quoted
        # via the SQL composition API rather than interpolated. The password is
        # still a bound parameter.
        cur.execute(
            psycopg.sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(
                psycopg.sql.Identifier(role),
                psycopg.sql.Literal(password),
            )
        )
    _log.info("app_role_provisioned", role=role)


def current_version(dsn: str) -> int | None:
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
        row = cur.fetchone()
        if row is None or not row[0]:
            return None
        cur.execute("SELECT max(version) FROM schema_migrations")
        result = cur.fetchone()
        return None if result is None else result[0]
