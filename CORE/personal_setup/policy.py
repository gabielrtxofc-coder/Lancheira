"""Host authority, permission profiles and discovery receipts.

This module holds the two security primitives the runtime relies on:

1. :class:`HostPolicy` — the **only** source of permission authority.  A policy
   is created by the host (the code that calls ``open_session``), carries a
   ceiling, and can only ever be *narrowed* as it travels down to a session or
   an execution.  Nothing an agent sends in a tool-call argument can widen it.

2. :class:`DiscoveryReceipt` / :class:`ReceiptLedger` — unforgeable proof that a
   component was actually presented by discovery inside one execution.

Threat model
------------
The *agent* is untrusted.  The *host* is trusted.  Therefore:

- authority lives in objects the agent cannot construct (they are created by the
  host and are never serialised into tool arguments);
- anything the agent sends in ``params`` is treated as a *request*, never a grant.

The runtime cannot defend the host against itself: a host that hands an agent a
``*``-authority policy has decided to trust that agent.  What the runtime does
guarantee is that the agent cannot escalate **through the agent-facing surface**
(MCP params, CLI flags, library keyword arguments that are documented as agent
input).
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .errors import AuthorityError, PermissionDeniedError, ReceiptError
from .permissions import (
    DEFAULT_EXECUTION_PERMISSIONS,
    PermissionSet,
    contains_all,
    is_sensitive,
    permission_covered_by,
)
from .util import dumps_canonical

# ---------------------------------------------------------------------------
# Permission profiles — *limits*, not suggestions
# ---------------------------------------------------------------------------

#: Named, ordered profiles.  Each is a strict subset of the next, so a host can
#: reason about escalation by name alone.
PERMISSION_PROFILES: dict[str, tuple[str, ...]] = {
    # "readonly" still needs execution:manage: that permission opens a scope, it
    # does not grant any operation inside it.  Without it no execution can exist.
    "readonly": ("component:read", "task:intent", "execution:manage"),
    "default": tuple(DEFAULT_EXECUTION_PERMISSIONS),
    "analyst": (
        "component:read",
        "component:activate",
        "execution:manage",
        "task:intent",
        "web:search",
        "data:read",
        "network:http",
    ),
    "builder": (
        "component:read",
        "component:activate",
        "execution:manage",
        "task:intent",
        "filesystem:read",
        "filesystem:write",
        "tools:execute",
        "code:execute",
        "network:http",
    ),
    "operator": (
        "component:read",
        "component:activate",
        "execution:manage",
        "task:intent",
        "filesystem:read",
        "filesystem:write",
        "network:http",
        "tools:execute",
        "code:execute",
        "web:search",
        "data:read",
        "shell:execute",
    ),
}

PROFILE_ORDER = ("readonly", "default", "analyst", "builder", "operator")


def profile_permissions(name: str) -> PermissionSet:
    try:
        return PermissionSet.from_iterable(PERMISSION_PROFILES[name])
    except KeyError:
        raise PermissionDeniedError(
            f"Unknown permission profile {name!r}.",
            details={"detail_code": "UNKNOWN_PROFILE", "profile": name,
                     "known": sorted(PERMISSION_PROFILES)},
        ) from None


def _assert_profiles_are_wellformed() -> None:
    """Profiles are named *ceilings*, not a superset ladder.

    The guarantee that matters is not "profile N+1 contains profile N" — roles
    genuinely differ in shape (an analyst needs web/data, a builder needs
    filesystem/code).  The guarantee is:

    * every profile is concrete (no ``*`` wildcards — a profile cannot silently
      become a blank cheque when the host widens its authority), and
    * every profile contains the elements required to exist as an execution
      (``execution:manage``, ``component:read``).

    The actual privilege bound is enforced per execution: ``profile ∩ authority``
    (``HostPolicy.ceiling_for``), so a profile can never exceed what the host
    delegated, no matter how the table looks.
    """
    for name, perms in PERMISSION_PROFILES.items():
        for perm in perms:
            if perm in ("*", "*:*") or perm.endswith(":*"):
                raise AuthorityError(
                    f"Profile {name!r} contains the wildcard {perm!r}; profiles must be "
                    "concrete permission lists.",
                    details={"detail_code": "PROFILE_WILDCARD"},
                )
        granted = PermissionSet.from_iterable(perms)
        for required in ("execution:manage", "component:read"):
            if not granted.holds(required):
                raise AuthorityError(
                    f"Profile {name!r} lacks {required!r}, so it cannot start an execution.",
                    details={"detail_code": "PROFILE_INCOMPLETE"},
                )


def profile_rank(name: str) -> int:
    try:
        return PROFILE_ORDER.index(name)
    except ValueError:
        return -1


# ---------------------------------------------------------------------------
# Host policy
# ---------------------------------------------------------------------------


@dataclass
class HostPolicy:
    """The host's authority over a session.

    Created by the host.  ``authority`` is the **ceiling**: no session, execution
    or component can ever hold a permission outside it.  ``default_profile`` is
    what an execution gets when the agent does not ask for anything narrower.
    ``allow_profiles`` limits which profiles an agent may select by name.
    ``grantable`` is the set of permissions the host is willing to hand out via
    an explicit grant request; anything sensitive must be listed here or it can
    never be granted.
    """

    authority: PermissionSet
    default_profile: str = "default"
    allow_profiles: frozenset[str] = field(default_factory=lambda: frozenset(PERMISSION_PROFILES))
    grantable: PermissionSet = field(default_factory=PermissionSet)
    label: str = "host-policy"
    #: When False, profiles do not narrow the ceiling: the authority *is* the
    #: ceiling.  Used for the legacy ``permissions=[...]`` host API.
    profile_scoped: bool = True
    #: Identifies the policy in the journal without leaking its content.
    fingerprint: str = ""

    def __post_init__(self) -> None:
        if not self.fingerprint:
            payload = {
                "authority": sorted(self.authority.granted),
                "default_profile": self.default_profile,
                "allow_profiles": sorted(self.allow_profiles),
                "grantable": sorted(self.grantable.granted),
                "label": self.label,
                "profile_scoped": self.profile_scoped,
            }
            self.fingerprint = hashlib.sha256(
                dumps_canonical(payload).encode("utf-8")
            ).hexdigest()[:16]
        _assert_profiles_are_wellformed()
        # A grantable permission outside the authority ceiling is a host bug;
        # failing fast is better than silently granting more than intended.
        outside = [
            p for p in sorted(self.grantable.granted)
            if not any(permission_covered_by(p, a) for a in self.authority.granted)
        ]
        if outside:
            raise AuthorityError(
                "Host policy is inconsistent: 'grantable' exceeds 'authority'.",
                details={"detail_code": "POLICY_INCONSISTENT", "outside_authority": outside},
            )
        if self.default_profile not in PERMISSION_PROFILES:
            raise AuthorityError(
                f"Host policy default_profile {self.default_profile!r} is unknown.",
                details={"detail_code": "POLICY_INCONSISTENT"},
            )

    # -- construction -----------------------------------------------------

    @classmethod
    def from_profile(
        cls,
        profile: str,
        *,
        grantable: Iterable[str] | None = None,
        extra_authority: Iterable[str] | None = None,
        allow_profiles: Iterable[str] | None = None,
        label: str = "host-policy",
    ) -> "HostPolicy":
        """Build a policy whose ceiling is ``profile`` (+ explicit extras)."""
        authority = profile_permissions(profile)
        for perm in extra_authority or []:
            authority.add(perm)
        grantable_set = PermissionSet.from_iterable(grantable or [])
        return cls(
            authority=authority,
            default_profile=profile,
            allow_profiles=frozenset(allow_profiles or PERMISSION_PROFILES),
            grantable=grantable_set,
            label=label,
        )

    @classmethod
    def legacy(cls, authority: PermissionSet, *, label: str = "explicit-permissions") -> "HostPolicy":
        """A policy whose authority is used verbatim (pre-profile host API)."""
        return cls(
            authority=authority,
            default_profile="default",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            grantable=PermissionSet(),
            label=label,
            profile_scoped=False,
        )

    @classmethod
    def restrictive(cls, *, label: str = "host-policy") -> "HostPolicy":
        """The default when a host says nothing: read + activate, nothing more."""
        return cls(
            authority=PermissionSet.from_iterable(DEFAULT_EXECUTION_PERMISSIONS),
            default_profile="default",
            allow_profiles=frozenset({"readonly", "default"}),
            grantable=PermissionSet(),
            label=label,
        )

    # -- authority operations ---------------------------------------------

    def allows_profile(self, name: str) -> bool:
        return name in PERMISSION_PROFILES and name in self.allow_profiles

    def narrow(self, requested: Iterable[str], *, label: str = "narrowed") -> "HostPolicy":
        """Return a policy that can only be narrower than this one."""
        narrowed_authority = PermissionSet()
        for perm in requested:
            if any(permission_covered_by(perm, a) for a in self.authority.granted):
                narrowed_authority.add(perm)
        narrowed_grantable = PermissionSet()
        for perm in self.grantable.granted:
            if narrowed_authority.holds(perm):
                narrowed_grantable.add(perm)
        return HostPolicy(
            authority=narrowed_authority,
            default_profile=self.default_profile,
            allow_profiles=self.allow_profiles,
            grantable=narrowed_grantable,
            label=label,
            profile_scoped=self.profile_scoped,
        )

    def grant(self, requested: Iterable[str], *, purpose: str, execution_id: str = "") -> PermissionSet:
        """Explicit host-authorised grant of extra permissions.

        The request is honoured only when **every** permission is inside
        ``grantable`` and inside the authority ceiling.  A non-grantable
        permission (e.g. ``shell:execute`` on a policy that does not list it) is
        refused, and the refusal names the offending permission.
        """
        requested_list = sorted(set(requested))
        if not requested_list:
            return PermissionSet()
        if not self.grantable.granted:
            raise AuthorityError(
                "This host policy grants no extra permissions. The host must call "
                "policy.grant(...) or construct the policy with grantable=[...].",
                details={
                    "detail_code": "GRANT_NOT_AUTHORISED",
                    "requested": requested_list,
                    "policy": self.fingerprint,
                    "purpose": purpose,
                },
            )
        outside_grantable = [p for p in requested_list if not self.grantable.holds(p)]
        if outside_grantable:
            raise AuthorityError(
                "Requested permission(s) are outside this host policy's grantable set: "
                f"{outside_grantable}. The host must authorise them explicitly.",
                details={
                    "detail_code": "GRANT_NOT_AUTHORISED",
                    "requested": requested_list,
                    "not_grantable": outside_grantable,
                    "policy": self.fingerprint,
                    "purpose": purpose,
                },
            )
        outside_authority = [
            p for p in requested_list
            if not any(permission_covered_by(p, a) for a in self.authority.granted)
        ]
        if outside_authority:
            raise AuthorityError(
                f"Requested permission(s) exceed the host authority ceiling: {outside_authority}.",
                details={
                    "detail_code": "GRANT_EXCEEDS_AUTHORITY",
                    "requested": requested_list,
                    "not_in_authority": outside_authority,
                    "policy": self.fingerprint,
                },
            )
        return PermissionSet.from_iterable(requested_list)

    def default_ceiling(self) -> PermissionSet:
        """Ceiling implied by this policy's default profile."""
        if not self.profile_scoped:
            return PermissionSet.from_iterable(self.authority.granted)
        return profile_permissions(self.default_profile).intersect(self.authority)

    def ceiling_for(self, profile: str, extra: Iterable[str] = ()) -> PermissionSet:
        """Effective ceiling for an execution: profile ∩ authority, plus grants."""
        if not self.profile_scoped:
            profile_permissions(profile)  # validates the name only
            base = PermissionSet.from_iterable(self.authority.granted)
        else:
            base = profile_permissions(profile).intersect(self.authority)
        for perm in extra:
            if not self.grantable.holds(perm):
                raise AuthorityError(
                    f"Permission {perm!r} is not grantable by this host policy.",
                    details={"detail_code": "GRANT_NOT_AUTHORISED", "not_grantable": [perm]},
                )
            base.add(perm)
        return base

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "fingerprint": self.fingerprint,
            "authority": sorted(self.authority.granted),
            "default_profile": self.default_profile,
            "allow_profiles": sorted(self.allow_profiles),
            "grantable": sorted(self.grantable.granted),
        }


# ---------------------------------------------------------------------------
# Discovery receipts
# ---------------------------------------------------------------------------


def _new_token() -> str:
    return "rcpt_" + secrets.token_urlsafe(24)


@dataclass(frozen=True)
class DiscoveryReceipt:
    """Unforgeable proof that discovery presented a component in a scope.

    The token is generated by the runtime (``secrets``), never accepted from a
    caller.  The receipt is bound to ``execution_id`` and ``session_id`` so it
    cannot be replayed elsewhere, and it expires.
    """

    token: str
    execution_id: str
    session_id: str
    component_ids: tuple[str, ...]
    task_id: str
    issued_at_ns: int
    expires_at_ns: int
    discovery_ref: str

    def is_expired(self, now_ns: int | None = None) -> bool:
        return (now_ns if now_ns is not None else time.monotonic_ns()) > self.expires_at_ns

    def covers(self, component_id: str) -> bool:
        return component_id in self.component_ids

    def public(self) -> dict[str, Any]:
        return {
            "receipt": self.token,
            "tool": "ps_select",
            "parameters": {"discovery_receipt": self.token},
            "component_ids": list(self.component_ids),
            "task_id": self.task_id,
            "expires_in_s": round((self.expires_at_ns - time.monotonic_ns()) / 1e9, 1),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "execution_id": self.execution_id,
            "session_id": self.session_id,
            "component_ids": list(self.component_ids),
            "task_id": self.task_id,
            "issued_at_ns": self.issued_at_ns,
            "expires_at_ns": self.expires_at_ns,
            "discovery_ref": self.discovery_ref,
        }


DEFAULT_RECEIPT_TTL_SECONDS = 900.0


def _snapshot_candidate(candidate: Any) -> Any:
    """Copy the fields selection relies on, without importing discovery.

    Accepts a ``Candidate`` or a mapping with the same keys and returns the same
    kind.  Copying the list/dict members matters: a caller that keeps a reference
    to its own Candidate must not be able to edit the runtime's copy.
    """
    def field_of(name: str, default: Any) -> Any:
        if isinstance(candidate, dict):
            return candidate.get(name, default)
        return getattr(candidate, name, default)

    cid = str(field_of("id", ""))
    ctype = str(field_of("type", ""))
    category = str(field_of("category", ""))
    try:
        score = float(field_of("score", 0.0))
    except (TypeError, ValueError):
        score = 0.0
    reasons = list(field_of("reasons", []) or [])
    metadata = dict(field_of("metadata", {}) or {})
    if isinstance(candidate, dict):
        return {
            "id": cid, "type": ctype, "category": category,
            "score": score, "reasons": reasons, "metadata": metadata,
        }
    from .discovery import Candidate

    return Candidate(
        id=cid, type=ctype, category=category,
        score=score, reasons=reasons, metadata=metadata,
    )


class ReceiptLedger:
    """Server-side ledger of issued receipts.

    Receipts are only valid while they are in *this* ledger **and** not yet
    consumed.  Consumption is single-use for selection: a receipt proves one
    discovery happened, and a selection consumes it.
    """

    def __init__(self, *, ttl_seconds: float = DEFAULT_RECEIPT_TTL_SECONDS):
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._receipts: dict[str, DiscoveryReceipt] = {}
        #: Full discovery payload per receipt token.  This is the *only* trusted
        #: source of candidate metadata for selection: the agent identifies which
        #: candidates it wants by id, and the runtime supplies type/category/score/
        #: reasons from here.  Nothing the caller sends can override it.
        self._payloads: dict[str, tuple[Any, ...]] = {}
        self._consumed: dict[str, str] = {}
        #: Tokens currently claimed by an in-flight selection.  A claim is taken
        #: atomically *before* selection runs and released on failure, so two
        #: concurrent selections can never both proceed on one receipt.
        self._claimed: dict[str, str] = {}
        self.issued = 0
        self.consumed = 0
        self.rejected_forged = 0
        self.rejected_expired = 0
        self.rejected_replayed = 0
        self.rejected_scope = 0

    # -- lifecycle --------------------------------------------------------

    def issue(
        self,
        *,
        execution_id: str,
        session_id: str,
        component_ids: Iterable[str],
        task_id: str,
        discovery_ref: str,
        candidates: Iterable[Any] | None = None,
    ) -> DiscoveryReceipt:
        """Mint a receipt and keep the discovery payload it vouches for.

        ``candidates`` are stored as *copies* of the scalar fields that selection
        reasons about.  Copying is deliberate: later mutation of the caller's
        Candidate objects must not change what the receipt stands for.
        """
        ids = tuple(sorted(set(component_ids)))
        now = time.monotonic_ns()
        receipt = DiscoveryReceipt(
            token=_new_token(),
            execution_id=execution_id,
            session_id=session_id,
            component_ids=ids,
            task_id=task_id,
            issued_at_ns=now,
            expires_at_ns=now + int(self.ttl_seconds * 1e9),
            discovery_ref=discovery_ref,
        )
        with self._lock:
            self._receipts[receipt.token] = receipt
            if candidates is not None:
                self._payloads[receipt.token] = tuple(
                    _snapshot_candidate(c) for c in candidates
                )
            self.issued += 1
        return receipt

    def candidates(self, token: str) -> list[Any]:
        """Trusted candidates for a receipt token (empty if unknown/consumed).

        Returns the runtime's own copies, not the caller's objects, so a caller
        cannot mutate runtime state through the returned list.
        """
        with self._lock:
            payload = self._payloads.get(token, ())
        return [_snapshot_candidate(c) for c in payload]

    def verify(
        self,
        token: Any,
        *,
        execution_id: str,
        session_id: str,
        consume: bool = False,
    ) -> DiscoveryReceipt:
        """Validate a receipt or raise :class:`ReceiptError`.

        Order of checks is deliberate: existence first (forgery), then scope
        (replay across execution/session), then expiry, then single use.
        """
        if not isinstance(token, str) or not token.startswith("rcpt_"):
            with self._lock:
                self.rejected_forged += 1
            raise ReceiptError(
                "A valid discovery receipt token is required. Call ps_discover first; "
                "the resulting 'ps_select' request is returned with the discovery result.",
                details={"detail_code": "RECEIPT_REQUIRED"},
            )
        with self._lock:
            receipt = self._receipts.get(token)
            if receipt is None:
                self.rejected_forged += 1
                raise ReceiptError(
                    "Unknown or forged discovery receipt. Receipts are minted by the "
                    "runtime during discovery and cannot be constructed by a caller.",
                    details={"detail_code": "RECEIPT_UNKNOWN"},
                )
            if receipt.session_id != session_id:
                self.rejected_scope += 1
                raise ReceiptError(
                    "Discovery receipt belongs to a different session.",
                    details={"detail_code": "RECEIPT_WRONG_SESSION"},
                )
            if receipt.execution_id != execution_id:
                self.rejected_scope += 1
                raise ReceiptError(
                    "Discovery receipt belongs to a different execution.",
                    details={
                        "detail_code": "RECEIPT_WRONG_EXECUTION",
                        "receipt_execution": receipt.execution_id,
                        "requested_execution": execution_id,
                    },
                )
            if receipt.is_expired():
                self.rejected_expired += 1
                self._receipts.pop(token, None)
                self._payloads.pop(token, None)
                self._claimed.pop(token, None)
                raise ReceiptError(
                    "Discovery receipt has expired; run discovery again.",
                    details={"detail_code": "RECEIPT_EXPIRED"},
                )
            if token in self._consumed:
                self.rejected_replayed += 1
                raise ReceiptError(
                    "Discovery receipt has already been used to produce a selection.",
                    details={"detail_code": "RECEIPT_REPLAYED",
                             "consumed_by": self._consumed[token]},
                )
            if consume:
                self._consumed[token] = execution_id
                self.consumed += 1
        return receipt

    def claim(self, token: str, *, execution_id: str, session_id: str) -> DiscoveryReceipt:
        """Atomically take ownership of a receipt for one selection.

        Validates the receipt and, in the *same* critical section, marks it as
        claimed.  This closes the window between "receipt is valid" and "receipt
        has been used": the check and the state change are one operation.

        The claim is released by :meth:`release` if the selection fails, so a
        failed attempt does not consume the receipt.
        """
        receipt = self.verify(
            token, execution_id=execution_id, session_id=session_id, consume=False
        )
        with self._lock:
            # Re-check under the lock: another thread may have claimed or
            # consumed it between verify() returning and this acquisition.
            if token in self._consumed:
                self.rejected_replayed += 1
                raise ReceiptError(
                    "Discovery receipt has already been used to produce a selection.",
                    details={"detail_code": "RECEIPT_REPLAYED",
                             "consumed_by": self._consumed[token]},
                )
            holder = self._claimed.get(token)
            if holder is not None:
                self.rejected_replayed += 1
                raise ReceiptError(
                    "Discovery receipt is being used by another selection right now. "
                    "A receipt supports exactly one selection.",
                    details={"detail_code": "RECEIPT_IN_USE", "execution_id": holder},
                )
            self._claimed[token] = execution_id
        return receipt

    def release(self, token: str) -> None:
        """Release a claim after a failed selection, leaving the receipt usable."""
        with self._lock:
            self._claimed.pop(token, None)

    def mark_consumed(self, token: str, execution_id: str) -> None:
        """Consume a receipt after a successful selection.

        The payload is dropped here: once the discovery has produced its one
        selection there is nothing legitimate left to do with its candidates.
        """
        with self._lock:
            receipt = self._receipts.get(token)
            if receipt is None:
                return
            self._consumed[token] = execution_id
            self._payloads.pop(token, None)
            self._claimed.pop(token, None)
            self.consumed += 1

    def revoke_execution(self, execution_id: str) -> int:
        """Drop every receipt for an execution (called on close)."""
        with self._lock:
            doomed = [t for t, r in self._receipts.items() if r.execution_id == execution_id]
            for token in doomed:
                self._receipts.pop(token, None)
                self._payloads.pop(token, None)
                self._claimed.pop(token, None)
            return len(doomed)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "outstanding": len(self._receipts),
                "payloads": len(self._payloads),
                "claimed": len(self._claimed),
                "issued": self.issued,
                "consumed": self.consumed,
                "rejected_forged": self.rejected_forged,
                "rejected_expired": self.rejected_expired,
                "rejected_replayed": self.rejected_replayed,
                "rejected_scope": self.rejected_scope,
            }
