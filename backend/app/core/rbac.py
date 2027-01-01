r"""Human role-based access control (Blueprint §6.2).

This module is the **single authoritative definition** of the organization role
matrix. Nothing else in the codebase decides what a role may do: endpoints and
services ask for a :class:`Capability` and this table answers.

    | Role      | View | Run agents | Edit registry | Edit grants/policies | Decide approvals | Manage members |
    |-----------|------|------------|---------------|----------------------|------------------|----------------|
    | owner     | Yes  | Yes        | Yes           | Yes                  | Yes              | Yes            |
    | admin     | Yes  | Yes        | Yes           | Yes                  | Yes              | Yes*           |
    | approver  | Yes  | No         | No            | No                   | Yes              | No             |
    | developer | Yes  | Yes        | Yes           | No                   | No               | No             |
    | viewer    | Yes  | No         | No            | No                   | No               | No             |

\* ``admin`` may manage members, but only *below its own privilege level*: it
cannot create, promote, demote or remove an ``admin`` or an ``owner``. Only an
``owner`` can mint an ``admin`` (see :func:`outranks`), which keeps role
management escalation-proof without making the organization owner a
bottleneck.

Roles are assigned per organization membership, so the same person can hold a
different role in each organization they belong to. Every capability check
fails closed: an unknown or legacy role grants nothing.
"""

from enum import Enum

ROLE_OWNER = "owner"
ROLE_ADMIN = "admin"
ROLE_APPROVER = "approver"
ROLE_DEVELOPER = "developer"
ROLE_VIEWER = "viewer"

#: Every role the platform accepts, ordered from most to least privileged.
ALL_ROLES: tuple[str, ...] = (
    ROLE_OWNER,
    ROLE_ADMIN,
    ROLE_APPROVER,
    ROLE_DEVELOPER,
    ROLE_VIEWER,
)

#: Roles an owner may assign when adding a member. The ``owner`` role is
#: never minted through the API: an organization is created with its first
#: owner and that membership is protected from demotion or removal.
INVITABLE_ROLES: tuple[str, ...] = (
    ROLE_ADMIN,
    ROLE_APPROVER,
    ROLE_DEVELOPER,
    ROLE_VIEWER,
)

#: Role granted to a newly invited member unless another is specified.
DEFAULT_ROLE = ROLE_VIEWER

#: Owner and admin: the roles permitted to read organization-wide security and
#: audit data (Blueprint §9 ``admin+`` endpoints).
ADMIN_ROLES: frozenset[str] = frozenset({ROLE_OWNER, ROLE_ADMIN})


class Capability(str, Enum):
    """A dashboard action guarded by the role matrix."""

    VIEW = "view"
    RUN_AGENTS = "run_agents"
    EDIT_REGISTRY = "edit_registry"
    EDIT_GRANTS_POLICIES = "edit_grants_policies"
    DECIDE_APPROVALS = "decide_approvals"
    MANAGE_MEMBERS = "manage_members"


ROLE_CAPABILITIES: dict[str, frozenset[Capability]] = {
    ROLE_OWNER: frozenset(Capability),
    ROLE_ADMIN: frozenset(
        {
            Capability.VIEW,
            Capability.RUN_AGENTS,
            Capability.EDIT_REGISTRY,
            Capability.EDIT_GRANTS_POLICIES,
            Capability.DECIDE_APPROVALS,
            Capability.MANAGE_MEMBERS,
        }
    ),
    ROLE_APPROVER: frozenset(
        {
            Capability.VIEW,
            Capability.DECIDE_APPROVALS,
        }
    ),
    ROLE_DEVELOPER: frozenset(
        {
            Capability.VIEW,
            Capability.RUN_AGENTS,
            Capability.EDIT_REGISTRY,
        }
    ),
    ROLE_VIEWER: frozenset(
        {
            Capability.VIEW,
        }
    ),
}

#: Relative privilege of each role, used for the escalation guard. ``owner``
#: outranks every other role, ``viewer`` outranks nothing.
ROLE_PRIVILEGE: dict[str, int] = {
    ROLE_OWNER: 5,
    ROLE_ADMIN: 4,
    ROLE_APPROVER: 3,
    ROLE_DEVELOPER: 2,
    ROLE_VIEWER: 1,
}


def is_valid_role(role: str) -> bool:
    """Return ``True`` when ``role`` is a recognised membership role."""

    return role in ROLE_CAPABILITIES


def has_capability(role: str, capability: Capability) -> bool:
    """Return ``True`` when ``role`` grants ``capability``.

    Unknown roles grant nothing (fail-closed).
    """

    return capability in ROLE_CAPABILITIES.get(role, frozenset())


def role_privilege(role: str) -> int:
    """Return the privilege level of ``role``; unknown roles score ``0``.

    Scoring unknown roles lowest keeps every comparison fail-closed: a legacy
    or corrupt role value can never outrank a real one.
    """

    return ROLE_PRIVILEGE.get(role, 0)


def outranks(actor_role: str, target_role: str) -> bool:
    """Return ``True`` when ``actor_role`` may act on ``target_role``.

    Used by membership management to refuse privilege escalation: an actor may
    only assign roles, and only modify memberships, that sit *strictly below*
    its own privilege level. Consequently an ``admin`` can never grant or
    revoke ``admin``/``owner`` and an ``owner`` can never demote itself.
    """

    return role_privilege(actor_role) > role_privilege(target_role)
