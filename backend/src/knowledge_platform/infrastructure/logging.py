"""Structured logging.

Logs are emitted as JSON objects rather than formatted strings so that fields
such as request_id and tenant_id can be queried directly. A human reading a
terminal gets the console renderer instead, selected by configuration.

`request_id` and `tenant_id` are held in context variables and merged into every
event automatically, which means a log call deep in the stack does not have to
thread identifiers through its signature to remain correlatable.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import MutableMapping
from contextvars import ContextVar
from typing import Any

import structlog

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_tenant_id: ContextVar[str | None] = ContextVar("tenant_id", default=None)


def bind_request_context(*, request_id: str, tenant_id: str | None = None) -> None:
    _request_id.set(request_id)
    _tenant_id.set(tenant_id)


def current_request_id() -> str | None:
    return _request_id.get()


def _merge_request_context(
    _logger: Any, _method: str, event: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    if (rid := _request_id.get()) is not None:
        event["request_id"] = rid
    if (tid := _tenant_id.get()) is not None:
        event["tenant_id"] = tid
    return event


def configure_logging(*, level: str = "info", fmt: str = "json") -> None:
    """Install the processor chain. Call once, before anything logs."""
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=getattr(logging, level.upper()),
    )

    # HTTP clients log a line per request at INFO. At this layer that is one
    # line per embedding call and one per index query -- so a single search
    # emits several, none of which carry a request id, burying the application
    # events that do. Their WARNING and above still surface.
    for noisy in ("httpx", "httpcore", "urllib3", "botocore", "aiobotocore", "qdrant_client"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Processors run in order; each receives the event dict from the previous.
    processors: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,
        _merge_request_context,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        # Turns an active exception into a serializable "exception" field
        # instead of letting a traceback reach a client.
        structlog.processors.format_exc_info,
    ]

    if fmt == "json":
        processors.append(structlog.processors.JSONRenderer())
    else:
        processors.append(structlog.dev.ConsoleRenderer(colors=True))

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level.upper())),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)  # type: ignore[no-any-return]
