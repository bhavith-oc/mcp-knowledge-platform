"""MCP Knowledge Platform backend.

Layering, outermost to innermost:

    api            transport adapters (ConnectRPC handlers, MCP, health)
    adapters       implementations of domain ports (Postgres, Qdrant, S3, TEI)
    application    use cases that orchestrate domain objects and ports
    domain         entities, value objects, port interfaces, domain errors

Dependencies point inward only. `domain` imports nothing from the other three
layers, which is what keeps the business rules testable without infrastructure.
"""

__version__ = "0.1.0"
