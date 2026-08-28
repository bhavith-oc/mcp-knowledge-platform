"""Authorization checks.

These live in the application layer, not in a transport handler. That placement
is the whole point: ConnectRPC calls them today and the MCP adapter will call
the same application services in Phase 11, so an MCP tool cannot retrieve
anything the same principal could not retrieve over RPC.

If these checks lived in a Connect handler, adding MCP would mean
re-implementing them — and the re-implementation is where they get forgotten.
"""

from __future__ import annotations

from knowledge_platform.application.context import CallContext
from knowledge_platform.domain.errors import NotFoundError, PermissionDeniedError
from knowledge_platform.domain.identifiers import is_identifier
from knowledge_platform.domain.identity import Principal, Role
from knowledge_platform.domain.ports import UnitOfWork


def require_org_role(principal: Principal, role: Role) -> None:
    """Require an organization-wide role."""
    if not principal.has_role(role):
        raise PermissionDeniedError(
            "You do not have permission to perform this action.",
            log_detail=(
                f"subject={principal.subject} tenant={principal.tenant_id} "
                f"required={role.value} held={sorted(r.value for r in principal.org_roles)}"
            ),
        )


def require_knowledge_base_access(principal: Principal, knowledge_base_id: str, role: Role) -> None:
    """Require a role on a specific knowledge base.

    Raises `NotFoundError`, not `PermissionDeniedError`.

    The caller may not know the base exists, and distinguishing "forbidden"
    from "absent" turns the API into an oracle: an attacker with a list of
    candidate identifiers learns which are real by watching which error comes
    back. Returning the same error for both removes that signal.

    The log line records the real reason, so an operator investigating a
    support request can still tell the two apart.
    """
    if not principal.has_role(role, knowledge_base_id):
        raise NotFoundError(
            "That knowledge base does not exist, or you do not have access to it.",
            log_detail=(
                f"subject={principal.subject} tenant={principal.tenant_id} "
                f"kb={knowledge_base_id} required={role.value}"
            ),
        )


def visible_knowledge_bases(principal: Principal) -> frozenset[str] | None:
    """Knowledge bases this principal may read.

    `None` means "every base in the tenant", which is the case for a principal
    holding an organization-wide reader or admin role. A caller must treat
    `None` as "do not narrow" rather than as "narrow to nothing" — the
    difference between showing everything and showing nothing.
    """
    if principal.has_role(Role.KB_READER):
        return None
    return principal.readable_knowledge_bases()


async def require_readable_base(uow: UnitOfWork, ctx: CallContext, knowledge_base_id: str) -> None:
    """Reject a knowledge base that is malformed, absent, or unreadable.

    All three raise `NotFoundError`, so they are indistinguishable to a caller
    — otherwise the API becomes an oracle for which identifiers are real.

    The **existence** check is the part that is easy to leave out, and leaving
    it out is not harmless. `require_knowledge_base_access` passes for any
    identifier when the principal holds an organization-wide role, so an
    administrator who mistypes a base id would otherwise get a confidently
    empty result rather than an error. For a search filter that is worse than
    for a listing: the caller believes they searched somewhere they did not.

    Shared rather than duplicated per service, because a security check that
    exists in two places is a security check that will exist in one.
    """
    if not is_identifier(knowledge_base_id):
        raise NotFoundError(
            "That knowledge base does not exist, or you do not have access to it.",
            log_detail=f"malformed knowledge base id {knowledge_base_id!r}",
        )

    require_knowledge_base_access(ctx.principal, knowledge_base_id, Role.KB_READER)

    if await uow.knowledge_bases.get(knowledge_base_id) is None:
        raise NotFoundError(
            "That knowledge base does not exist, or you do not have access to it.",
            log_detail=f"knowledge base {knowledge_base_id} absent in tenant {ctx.tenant_id}",
        )
