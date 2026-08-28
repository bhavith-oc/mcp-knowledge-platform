"""The database schema must agree with the Protobuf contract and the domain.

Three vocabularies describe the same states: a proto enum, a Python StrEnum,
and a SQL CHECK constraint. Nothing but this file stops them drifting apart,
and a drift is silent -- a status the application can produce but the database
rejects only fails on the request that first uses it.
"""

from __future__ import annotations

import re

import psycopg
import pytest
from knowledge.v1 import common_pb2, ingestion_service_pb2

from knowledge_platform.domain.models import (
    DocumentStatus,
    IngestionStatus,
    IngestionStep,
    SourceKind,
)


def _check_values(dsn: str, table: str, constraint: str) -> set[str]:
    """Read the literal values out of a CHECK constraint's definition."""
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            """
            SELECT pg_get_constraintdef(c.oid)
              FROM pg_constraint c
              JOIN pg_class t ON t.oid = c.conrelid
             WHERE t.relname = %s AND c.conname = %s
            """,
            (table, constraint),
        ).fetchone()
    assert row is not None, f"constraint {constraint} not found on {table}"
    return set(re.findall(r"'([a-z_]+)'::text", row[0]))


def _proto_values(enum: object, prefix: str) -> set[str]:
    names = set(enum.keys())  # type: ignore[attr-defined]
    return {n.removeprefix(prefix).lower() for n in names if not n.endswith("_UNSPECIFIED")}


@pytest.mark.parametrize(
    ("table", "constraint", "domain_enum", "proto_enum", "prefix"),
    [
        (
            "documents",
            "documents_status_check",
            DocumentStatus,
            common_pb2.DocumentStatus,
            "DOCUMENT_STATUS_",
        ),
        (
            "sources",
            "sources_kind_check",
            SourceKind,
            common_pb2.SourceKind,
            "SOURCE_KIND_",
        ),
        (
            "ingestion_jobs",
            "ingestion_jobs_status_check",
            IngestionStatus,
            ingestion_service_pb2.IngestionStatus,
            "INGESTION_STATUS_",
        ),
        (
            "ingestion_jobs",
            "ingestion_jobs_step_check",
            IngestionStep,
            ingestion_service_pb2.IngestionStep,
            "INGESTION_STEP_",
        ),
    ],
    ids=["document_status", "source_kind", "ingestion_status", "ingestion_step"],
)
def test_check_constraint_matches_domain_and_proto(
    clean_database: object,
    owner_dsn: str,
    table: str,
    constraint: str,
    domain_enum: type,
    proto_enum: object,
    prefix: str,
) -> None:
    sql_values = _check_values(owner_dsn, table, constraint)
    domain_values = {member.value for member in domain_enum}
    proto_values = _proto_values(proto_enum, prefix)

    assert sql_values == domain_values, f"{table}.{constraint} disagrees with the domain enum"
    assert domain_values == proto_values, f"{domain_enum.__name__} disagrees with the proto enum"


def test_every_tenant_scoped_table_has_row_level_security(owner_dsn: str) -> None:
    """A new tenant-scoped table without a policy would leak silently.

    `tenants` and `users` are exempt by design: users are global, and tenants
    holds only a slug and display name.
    """
    exempt = {"tenants", "users", "schema_migrations"}

    with psycopg.connect(owner_dsn) as conn:
        rows = conn.execute(
            """
            SELECT relname, relrowsecurity, relforcerowsecurity
              FROM pg_class
             WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
            """
        ).fetchall()

    for name, enabled, forced in rows:
        if name in exempt:
            continue
        assert enabled, f"{name} has no row-level security"
        # Without FORCE, the owner bypasses its own policies.
        assert forced, f"{name} does not FORCE row-level security"


def test_every_tenant_scoped_foreign_key_includes_the_tenant(owner_dsn: str) -> None:
    """Referential integrity ignores row-level security.

    A single-column foreign key from one tenant-scoped table to another lets a
    scoped transaction reference another tenant's row. Every such key must be
    composite on (tenant_id, id) -- see migration 0007.
    """
    with psycopg.connect(owner_dsn) as conn:
        rows = conn.execute(
            """
            SELECT child.relname, c.conname, parent.relname, pg_get_constraintdef(c.oid)
              FROM pg_constraint c
              JOIN pg_class child  ON child.oid  = c.conrelid
              JOIN pg_class parent ON parent.oid = c.confrelid
             WHERE c.contype = 'f'
               AND child.relnamespace = 'public'::regnamespace
            """
        ).fetchall()

    # Parents that are not tenant-scoped: a reference to them cannot cross a
    # tenant boundary, because they have no tenant to cross.
    global_parents = {"tenants", "users"}

    offenders = [
        f"{child}.{name} -> {parent}: {definition}"
        for child, name, parent, definition in rows
        if parent not in global_parents and "tenant_id" not in definition
    ]
    assert not offenders, "foreign keys missing the tenant column:\n" + "\n".join(offenders)
