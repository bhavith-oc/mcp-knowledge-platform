"""Authenticated caller identity and the roles that constrain it.

Nothing in this module is derived from request bodies. A `Principal` is built
by the authentication middleware from a verified credential, and every
tenant-scoped query takes its tenant from `Principal.tenant_id`. That is the
single rule that makes cross-tenant retrieval structurally impossible rather
than merely discouraged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Role(StrEnum):
    """Roles ordered from least to most privileged within a tenant."""

    ORG_MEMBER = "org_member"
    KB_READER = "kb_reader"
    KB_EDITOR = "kb_editor"
    ADMIN = "admin"


# Role implication. Holding a role grants every role it implies, so a check for
# KB_READER succeeds for an ADMIN without the caller being granted each role
# explicitly.
_IMPLIES: dict[Role, frozenset[Role]] = {
    Role.ADMIN: frozenset({Role.ADMIN, Role.KB_EDITOR, Role.KB_READER, Role.ORG_MEMBER}),
    Role.KB_EDITOR: frozenset({Role.KB_EDITOR, Role.KB_READER, Role.ORG_MEMBER}),
    Role.KB_READER: frozenset({Role.KB_READER, Role.ORG_MEMBER}),
    Role.ORG_MEMBER: frozenset({Role.ORG_MEMBER}),
}


@dataclass(frozen=True, slots=True)
class Principal:
    """The verified caller of a request.

    Frozen so that no layer can mutate identity mid-request; an authorization
    decision made at the start of a request stays valid for its duration.
    """

    subject: str
    tenant_id: str
    org_roles: frozenset[Role] = field(default_factory=frozenset)

    # Per-knowledge-base grants, layered on top of organization-wide roles.
    kb_roles: dict[str, frozenset[Role]] = field(default_factory=dict)

    def effective_roles(self, knowledge_base_id: str | None = None) -> frozenset[Role]:
        """Every role held, expanded through the implication table."""
        held = set(self.org_roles)
        if knowledge_base_id is not None:
            held |= set(self.kb_roles.get(knowledge_base_id, frozenset()))

        expanded: set[Role] = set()
        for role in held:
            expanded |= _IMPLIES[role]
        return frozenset(expanded)

    def has_role(self, role: Role, knowledge_base_id: str | None = None) -> bool:
        return role in self.effective_roles(knowledge_base_id)

    def readable_knowledge_bases(self) -> frozenset[str]:
        """Knowledge bases this principal may read via an explicit grant.

        An empty set does not mean "nothing": a principal with an
        organization-wide reader or admin role may read every base in the
        tenant. Callers must consult `has_role` as well.
        """
        return frozenset(
            kb_id
            for kb_id, roles in self.kb_roles.items()
            if Role.KB_READER in {r for role in roles for r in _IMPLIES[role]}
        )
