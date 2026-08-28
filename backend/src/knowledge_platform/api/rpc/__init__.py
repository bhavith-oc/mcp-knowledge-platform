"""ConnectRPC handlers.

Handlers decode, delegate to one application service, and encode. They contain
no business logic and no authorization decisions -- both live in the
application layer, so the MCP adapter in Phase 11 inherits them rather than
reimplementing them.
"""

from knowledge_platform.api.rpc.admin import AdminHandler
from knowledge_platform.api.rpc.ingestion import IngestionHandler
from knowledge_platform.api.rpc.knowledge import KnowledgeHandler

__all__ = ["AdminHandler", "IngestionHandler", "KnowledgeHandler"]
