from __future__ import annotations

from knowledge_platform.domain.identity import Principal, Role


def test_admin_implies_every_lesser_role() -> None:
    principal = Principal(subject="a", tenant_id="t1", org_roles=frozenset({Role.ADMIN}))
    for role in Role:
        assert principal.has_role(role)


def test_member_does_not_imply_reader() -> None:
    principal = Principal(subject="a", tenant_id="t1", org_roles=frozenset({Role.ORG_MEMBER}))
    assert principal.has_role(Role.ORG_MEMBER)
    assert not principal.has_role(Role.KB_READER)
    assert not principal.has_role(Role.ADMIN)


def test_kb_grant_applies_only_to_that_knowledge_base() -> None:
    principal = Principal(
        subject="a",
        tenant_id="t1",
        org_roles=frozenset({Role.ORG_MEMBER}),
        kb_roles={"kb-1": frozenset({Role.KB_EDITOR})},
    )
    assert principal.has_role(Role.KB_EDITOR, "kb-1")
    assert principal.has_role(Role.KB_READER, "kb-1")
    assert not principal.has_role(Role.KB_EDITOR, "kb-2")
    assert not principal.has_role(Role.KB_READER, "kb-2")


def test_readable_knowledge_bases_expands_through_implication() -> None:
    principal = Principal(
        subject="a",
        tenant_id="t1",
        kb_roles={
            "kb-editor": frozenset({Role.KB_EDITOR}),
            "kb-member": frozenset({Role.ORG_MEMBER}),
        },
    )
    assert principal.readable_knowledge_bases() == frozenset({"kb-editor"})


def test_principal_is_immutable() -> None:
    import dataclasses

    import pytest

    principal = Principal(subject="a", tenant_id="t1")
    with pytest.raises(dataclasses.FrozenInstanceError):
        principal.tenant_id = "t2"  # type: ignore[misc]
