"""Use cases. One class per cohesive workflow, depending only on domain ports.

RPC handlers and MCP tools both call into this layer, which is what stops
business logic from being duplicated per transport.
"""
