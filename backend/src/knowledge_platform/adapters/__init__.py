"""Concrete implementations of the ports declared in `domain.ports`.

Each external system is reached through exactly one adapter so it can be
swapped (Qdrant for pgvector, TEI for another embedding server) without the
application layer changing.
"""
