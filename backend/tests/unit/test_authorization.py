"""Authorization decisions, in isolation.

These need no database: authorization is a pure function of the principal and
the resource identifier, which is exactly why it lives in the application layer
rather than in a handler.
"""

from __future__ import annotations

import pytest

from knowledge_platform.application.authorization import (
    require_knowledge_base_access,
    require_org_role,
    visible_knowledge_bases,
)
from knowledge_platform.domain.errors import NotFoundError, PermissionDeniedError
from knowledge_platform.domain.identity import Principal, Role

TENANT = "11111111-1111-1111-1111-111111111111"


def _principal(org: set[Role] | None = None, kb: dict[str, set[Role]] | None = None) -> Principal:
    return Principal(
        subject="someone@example.com",
        tenant_id=TENANT,
        org_roles=frozenset(org or set()),
        kb_roles={k: frozenset(v) for k, v in (kb or {}).items()},
    )


class TestOrgRole:
    def test_admin_passes_an_admin_check(self) -> None:
        require_org_role(_principal({Role.ADMIN}), Role.ADMIN)

    def test_member_fails_an_admin_check(self) -> None:
        with pytest.raises(PermissionDeniedError):
            require_org_role(_principal({Role.ORG_MEMBER}), Role.ADMIN)

    def test_a_principal_with_no_roles_fails(self) -> None:
        with pytest.raises(PermissionDeniedError):
            require_org_role(_principal(), Role.ORG_MEMBER)

    def test_the_denial_message_does_not_name_the_required_role(self) -> None:
        """Telling a caller what they lack maps out the permission model."""
        with pytest.raises(PermissionDeniedError) as exc:
            require_org_role(_principal({Role.ORG_MEMBER}), Role.ADMIN)
        assert "admin" not in exc.value.message.lower()
        # The operator-facing detail does name it.
        assert exc.value.log_detail is not None
        assert "admin" in exc.value.log_detail


class TestKnowledgeBaseAccess:
    def test_a_grant_on_the_base_passes(self) -> None:
        require_knowledge_base_access(
            _principal(kb={"kb-1": {Role.KB_READER}}), "kb-1", Role.KB_READER
        )

    def test_an_editor_grant_satisfies_a_reader_check(self) -> None:
        require_knowledge_base_access(
            _principal(kb={"kb-1": {Role.KB_EDITOR}}), "kb-1", Role.KB_READER
        )

    def test_a_grant_on_another_base_does_not(self) -> None:
        with pytest.raises(NotFoundError):
            require_knowledge_base_access(
                _principal(kb={"kb-1": {Role.KB_READER}}), "kb-2", Role.KB_READER
            )

    def test_denial_is_not_found_rather_than_permission_denied(self) -> None:
        """Distinguishing the two turns the API into an existence oracle.

        An attacker with a list of candidate identifiers would learn which are
        real by watching which error comes back.
        """
        with pytest.raises(NotFoundError):
            require_knowledge_base_access(_principal(), "kb-unknown", Role.KB_READER)

    def test_the_real_reason_is_still_logged(self) -> None:
        with pytest.raises(NotFoundError) as exc:
            require_knowledge_base_access(_principal(), "kb-9", Role.KB_READER)
        assert exc.value.log_detail is not None
        assert "kb-9" in exc.value.log_detail

    def test_an_admin_reaches_every_base(self) -> None:
        require_knowledge_base_access(_principal({Role.ADMIN}), "any-kb", Role.KB_EDITOR)


class TestVisibleKnowledgeBases:
    def test_an_org_reader_sees_everything(self) -> None:
        """None means "do not narrow", which is not the same as narrow to nothing."""
        assert visible_knowledge_bases(_principal({Role.KB_READER})) is None

    def test_an_admin_sees_everything(self) -> None:
        assert visible_knowledge_bases(_principal({Role.ADMIN})) is None

    def test_a_member_sees_only_granted_bases(self) -> None:
        allowed = visible_knowledge_bases(
            _principal({Role.ORG_MEMBER}, kb={"kb-1": {Role.KB_READER}})
        )
        assert allowed == frozenset({"kb-1"})

    def test_a_member_with_no_grants_sees_nothing(self) -> None:
        assert visible_knowledge_bases(_principal({Role.ORG_MEMBER})) == frozenset()
