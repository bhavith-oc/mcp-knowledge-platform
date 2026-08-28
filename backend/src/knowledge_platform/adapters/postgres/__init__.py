"""PostgreSQL adapter.

Plain SQL through psycopg 3, not an ORM. The queries are the part worth
understanding — which index each one uses, where the tenant filter sits — and
an ORM would hide exactly that.
"""

from knowledge_platform.adapters.postgres.database import PostgresDatabase

__all__ = ["PostgresDatabase"]
