"""Permission model and scope enforcement.

Permissions use the ``domain:action`` grammar:

    filesystem:read            web:search             browser:automate
    tools:execute              secret:read            network:http
    component:activate         component:read         execution:manage
    task:intent                composite:*            *:*

Activation is only permitted if every permission in ``permissions.grants`` is
held by the caller's granted set.  ``permissions.requires`` denotes permissions
that require explicit user consent *before* activation; the runtime refuses to
synthesise consent on the caller's behalf.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .errors import PermissionDeniedError, ScopeViolationError


def permission_matches(held: str, requested: str) -> bool:
    """Does holding ``held`` authorise ``requested``?"""
    if held == "*" or held == "*:*":
        return True
    if held == requested:
        return True
    if requested == "*" or requested == "*:*":
        return False
    held_domain, _, held_action = held.partition(":")
    req_domain, _, req_action = requested.partition(":")
    if held_action == "*":
        return held_domain == req_domain
    if req_action == "*":
        return False
    return False


def matches_any(held: Iterable[str], requested: str) -> bool:
    return any(permission_matches(h, requested) for h in held)


def permission_covered_by(held: str, ceiling: str) -> bool:
    """Is every authority in ``held`` also inside ``ceiling``?

    Used for privilege ceilings: a grant may only be *narrowed* as it travels
    from the host down to an execution.  ``filesystem:read`` is covered by
    ``filesystem:*`` and by ``*``; ``filesystem:*`` is not covered by
    ``filesystem:read``; ``shell:execute`` is not covered by anything narrower.
    """
    if held == ceiling:
        return True
    if ceiling in ("*", "*:*"):
        return True
    if held in ("*", "*:*"):
        # A global wildcard cannot be contained by a domain wildcard.
        return ceiling in ("*", "*:*")
    held_domain, _, held_action = held.partition(":")
    ceil_domain, _, ceil_action = ceiling.partition(":")
    if held_domain != ceil_domain:
        return False
    if ceil_action in ("*", ""):
        return True
    return held_action == ceil_action


def contains_all(granted: Iterable[str], requested: Iterable[str]) -> bool:
    """True when ``requested`` adds no authority beyond ``granted``."""
    granted = list(granted)
    return all(any(permission_covered_by(r, g) for g in granted) for r in requested)


# Domains that can only ever be granted by an explicit host policy, never by a
# component, a profile picked by an agent, or a caller-supplied argument.
SENSITIVE_DOMAINS = {
    "shell",
    "secret",
    "network",
    "browser",
    "fs",
    "filesystem",
    "code",
    "process",
    "docker",
    "cloud",
}


def is_sensitive(perm: str) -> bool:
    domain = perm.partition(":")[0]
    return domain in SENSITIVE_DOMAINS or perm in ("*", "*:*")


@dataclass
class PermissionSet:
    granted: set[str] = field(default_factory=set)
    denied: set[str] = field(default_factory=set)

    @classmethod
    def from_iterable(cls, perms: Iterable[str]) -> "PermissionSet":
        return cls(granted=set(perms))

    def add(self, perm: str) -> None:
        self.granted.add(perm)
        self.denied.discard(perm)

    def remove(self, perm: str) -> None:
        self.granted.discard(perm)
        self.denied.add(perm)

    def holds(self, perm: str) -> bool:
        if any(permission_matches(d, perm) for d in self.denied):
            return False
        return any(permission_matches(g, perm) for g in self.granted)

    def missing(self, required: Iterable[str]) -> list[str]:
        return [p for p in required if not self.holds(p)]

    def intersect(self, other: "PermissionSet") -> "PermissionSet":
        """Return a set holding only what both sides hold."""
        candidates = set(self.granted) | set(other.granted)
        kept = {p for p in candidates if self.holds(p) and other.holds(p)}
        denied = set(self.denied) | set(other.denied)
        return PermissionSet(granted=kept, denied=denied)

    def without_covered_by(self, ceiling: "PermissionSet") -> list[str]:
        """Granted permissions that fall outside ``ceiling``."""
        return [p for p in sorted(self.granted) if not ceiling.holds(p)]

    def to_dict(self) -> dict[str, list[str]]:
        return {"granted": sorted(self.granted), "denied": sorted(self.denied)}


# Default permission baseline for an execution that does not specify one.
# Deliberately narrow: nothing that touches the host beyond reading components.
DEFAULT_EXECUTION_PERMISSIONS = [
    "component:read",
    "component:activate",
    "execution:manage",
    "task:intent",
]

# Permissions that are broad and must be granted explicitly by the caller.
SENSITIVE_PERMISSIONS = {
    "filesystem:write",
    "filesystem:delete",
    "secret:read",
    "shell:execute",
    "network:http",
    "browser:automate",
}


def evaluate_activation(
    component: dict,
    held: PermissionSet,
) -> tuple[list[str], list[str]]:
    """Return (missing_grants, missing_requires) for a component."""
    perms = component.get("permissions", {}) or {}
    grants = perms.get("grants", []) or []
    requires = perms.get("requires", []) or []
    return held.missing(grants), held.missing(requires)


def enforce_activation(component: dict, held: PermissionSet, *, execution_id: str = "") -> None:
    missing_grants, missing_requires = evaluate_activation(component, held)
    if missing_grants:
        raise PermissionDeniedError(
            f"Cannot activate {component['id']}: caller lacks permission(s) {missing_grants}.",
            details={
                "detail_code": "MISSING_GRANTS",
                "component_id": component["id"],
                "missing": missing_grants,
                "execution_id": execution_id,
                "phase": "activation",
            },
        )
    if missing_requires:
        raise PermissionDeniedError(
            f"Cannot activate {component['id']}: explicit user consent required for "
            f"{missing_requires}. Pass these permissions in the request's 'permissions' list "
            "to record consent.",
            details={
                "detail_code": "CONSENT_REQUIRED",
                "component_id": component["id"],
                "missing": missing_requires,
                "execution_id": execution_id,
                "phase": "activation",
            },
        )


class ScopeGuard:
    """Enforces that operations stay inside an execution's active component set."""

    def __init__(self, execution_id: str, active_ids: set[str]):
        self.execution_id = execution_id
        self.active_ids = active_ids

    def require_active(self, component_id: str, *, operation: str) -> None:
        if component_id not in self.active_ids:
            raise ScopeViolationError(
                f"{operation} on {component_id!r} denied: component is not active in "
                f"execution {self.execution_id!r}.",
                details={
                    "detail_code": "COMPONENT_NOT_ACTIVE",
                    "execution_id": self.execution_id,
                    "component_id": component_id,
                    "operation": operation,
                    "active": sorted(self.active_ids),
                },
            )

    def require_permission(self, perm: str, held: PermissionSet, *, operation: str) -> None:
        if not held.holds(perm):
            raise ScopeViolationError(
                f"{operation} denied: permission {perm!r} is not held.",
                details={
                    "detail_code": "PERMISSION_NOT_HELD",
                    "execution_id": self.execution_id,
                    "operation": operation,
                    "permission": perm,
                },
            )
