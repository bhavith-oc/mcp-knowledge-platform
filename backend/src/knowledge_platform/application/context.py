"""What an application service needs besides its arguments."""

from __future__ import annotations

from dataclasses import dataclass

from knowledge_platform.domain.identity import Principal


@dataclass(frozen=True, slots=True)
class CallContext:
    """The caller, plus the identifiers that correlate this call.

    Passed explicitly rather than read from ambient context. An application
    service that takes its principal as an argument cannot accidentally run
    unauthenticated: there is no default, so omitting it is a type error rather
    than a silent escalation.
    """

    principal: Principal
    request_id: str = ""

    @property
    def tenant_id(self) -> str:
        """The only source of tenant scope in the system."""
        return self.principal.tenant_id
