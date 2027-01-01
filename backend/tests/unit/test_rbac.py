"""Unit tests for the authoritative organization role matrix (Blueprint §6.2).

These tests pin the single source of truth in :mod:`app.core.rbac`: the five
roles, the capability each grants, and the escalation ordering. They run
without a database because the matrix is pure data plus pure functions.
"""

import pytest

from app.core.rbac import (
    ADMIN_ROLES,
    ALL_ROLES,
    DEFAULT_ROLE,
    INVITABLE_ROLES,
    ROLE_ADMIN,
    ROLE_APPROVER,
    ROLE_CAPABILITIES,
    ROLE_DEVELOPER,
    ROLE_OWNER,
    ROLE_PRIVILEGE,
    ROLE_VIEWER,
    Capability,
    has_capability,
    is_valid_role,
    outranks,
    role_privilege,
)

#: Expected capability matrix, written out independently of the implementation
#: so a mistaken edit to ``ROLE_CAPABILITIES`` is caught here.
EXPECTED_MATRIX: dict[str, set[Capability]] = {
    ROLE_OWNER: {
        Capability.VIEW,
        Capability.RUN_AGENTS,
        Capability.EDIT_REGISTRY,
        Capability.EDIT_GRANTS_POLICIES,
        Capability.DECIDE_APPROVALS,
        Capability.MANAGE_MEMBERS,
    },
    ROLE_ADMIN: {
        Capability.VIEW,
        Capability.RUN_AGENTS,
        Capability.EDIT_REGISTRY,
        Capability.EDIT_GRANTS_POLICIES,
        Capability.DECIDE_APPROVALS,
        Capability.MANAGE_MEMBERS,
    },
    ROLE_APPROVER: {
        Capability.VIEW,
        Capability.DECIDE_APPROVALS,
    },
    ROLE_DEVELOPER: {
        Capability.VIEW,
        Capability.RUN_AGENTS,
        Capability.EDIT_REGISTRY,
    },
    ROLE_VIEWER: {
        Capability.VIEW,
    },
}


def test_matrix_defines_exactly_the_five_blueprint_roles():
    assert ALL_ROLES == (
        ROLE_OWNER,
        ROLE_ADMIN,
        ROLE_APPROVER,
        ROLE_DEVELOPER,
        ROLE_VIEWER,
    )
    assert set(ROLE_CAPABILITIES) == set(ALL_ROLES)
    assert set(ROLE_PRIVILEGE) == set(ALL_ROLES)


@pytest.mark.parametrize("role", ALL_ROLES)
@pytest.mark.parametrize("capability", list(Capability))
def test_capability_matrix_matches_expected(role, capability):
    expected = capability in EXPECTED_MATRIX[role]
    assert has_capability(role, capability) is expected


def test_owner_holds_every_capability():
    assert ROLE_CAPABILITIES[ROLE_OWNER] == frozenset(Capability)


def test_viewer_is_read_only():
    assert has_capability(ROLE_VIEWER, Capability.VIEW) is True
    for capability in Capability:
        if capability is Capability.VIEW:
            continue
        assert has_capability(ROLE_VIEWER, capability) is False


def test_approver_can_only_view_and_decide_approvals():
    assert ROLE_CAPABILITIES[ROLE_APPROVER] == frozenset(
        {Capability.VIEW, Capability.DECIDE_APPROVALS}
    )


def test_developer_cannot_edit_grants_decide_approvals_or_manage_members():
    for denied in (
        Capability.EDIT_GRANTS_POLICIES,
        Capability.DECIDE_APPROVALS,
        Capability.MANAGE_MEMBERS,
    ):
        assert has_capability(ROLE_DEVELOPER, denied) is False
    for allowed in (
        Capability.VIEW,
        Capability.RUN_AGENTS,
        Capability.EDIT_REGISTRY,
    ):
        assert has_capability(ROLE_DEVELOPER, allowed) is True


def test_admin_cannot_escalate_beyond_owner_via_matrix():
    # Admin matches owner capability-for-capability in the matrix; the
    # escalation guard (outranks) is what stops an admin minting an admin/owner.
    assert ROLE_CAPABILITIES[ROLE_ADMIN] == ROLE_CAPABILITIES[ROLE_OWNER]


@pytest.mark.parametrize(
    "role",
    ["owner", "admin", "approver", "developer", "viewer"],
)
def test_is_valid_role_accepts_every_matrix_role(role):
    assert is_valid_role(role) is True


@pytest.mark.parametrize("role", ["member", "superuser", "", "OWNER", "root"])
def test_is_valid_role_rejects_unknown_roles(role):
    assert is_valid_role(role) is False


@pytest.mark.parametrize("role", ["member", "root", "", "unknown"])
def test_has_capability_fails_closed_for_unknown_roles(role):
    for capability in Capability:
        assert has_capability(role, capability) is False


def test_default_role_is_the_least_privileged_viewer():
    assert DEFAULT_ROLE == ROLE_VIEWER


def test_invitable_roles_exclude_owner():
    assert ROLE_OWNER not in INVITABLE_ROLES
    assert set(INVITABLE_ROLES) == {
        ROLE_ADMIN,
        ROLE_APPROVER,
        ROLE_DEVELOPER,
        ROLE_VIEWER,
    }


def test_admin_roles_are_owner_and_admin_only():
    assert ADMIN_ROLES == frozenset({ROLE_OWNER, ROLE_ADMIN})


def test_role_privilege_is_a_strict_descending_total_order():
    ordered = [ROLE_OWNER, ROLE_ADMIN, ROLE_APPROVER, ROLE_DEVELOPER, ROLE_VIEWER]
    privileges = [role_privilege(role) for role in ordered]
    assert privileges == sorted(privileges, reverse=True)
    assert len(set(privileges)) == len(privileges)
    assert privileges[0] > 0


@pytest.mark.parametrize("role", ["member", "root", "", "unknown"])
def test_role_privilege_scores_unknown_roles_zero(role):
    assert role_privilege(role) == 0


@pytest.mark.parametrize(
    ("actor", "target", "expected"),
    [
        (ROLE_OWNER, ROLE_ADMIN, True),
        (ROLE_OWNER, ROLE_VIEWER, True),
        (ROLE_ADMIN, ROLE_APPROVER, True),
        (ROLE_ADMIN, ROLE_DEVELOPER, True),
        (ROLE_ADMIN, ROLE_VIEWER, True),
        (ROLE_APPROVER, ROLE_DEVELOPER, True),
        (ROLE_DEVELOPER, ROLE_VIEWER, True),
        # Same and higher privilege targets are never outranked.
        (ROLE_OWNER, ROLE_OWNER, False),
        (ROLE_ADMIN, ROLE_ADMIN, False),
        (ROLE_ADMIN, ROLE_OWNER, False),
        (ROLE_APPROVER, ROLE_APPROVER, False),
        (ROLE_APPROVER, ROLE_ADMIN, False),
        (ROLE_DEVELOPER, ROLE_DEVELOPER, False),
        (ROLE_VIEWER, ROLE_VIEWER, False),
        (ROLE_VIEWER, ROLE_DEVELOPER, False),
        # Unknown roles can never act on a real role, and no real role can
        # act on them (they are invisible to management).
        ("unknown", ROLE_VIEWER, False),
        (ROLE_OWNER, "unknown", True),
    ],
)
def test_outranks_enforces_escalation_boundaries(actor, target, expected):
    assert outranks(actor, target) is expected
