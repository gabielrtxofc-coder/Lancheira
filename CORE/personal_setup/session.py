"""Process-wide session.

A :class:`PersonalSetupSession` is what an integrating agent constructs once.
It owns:

- the registry (metadata catalogue) and its integrity state;
- the permission set the agent holds;
- the journals (persistent JSONL audit trail);
- active executions and their state (dynamic imports, active scopes);
- the per-call replay guard used to enforce activation receipts.

Nothing in this module loads component instructions.  Loading happens only
inside an execution, through the loader.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import (
    AuthorityError,
    PersonalSetupError,
    RegistryError,
    SessionClosedError,
)
from .journal import Journal
from .permissions import DEFAULT_EXECUTION_PERMISSIONS, PermissionSet
from .policy import HostPolicy, ReceiptLedger
from .registry import CapabilityRegistry
from .util import (
    RUNTIME_VERSION,
    SPEC_VERSION,
    registry_root_from_any,
    utc_now_iso,
)

DEFAULT_JOURNAL_ROOT = ".runtime"


@dataclass
class CallerIdentity:
    name: str = "external-agent"
    version: str = ""
    host: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "host": self.host, **self.extra}


class PersonalSetupSession:
    def __init__(
        self,
        root: str | Path | None = None,
        *,
        permissions: list[str] | None = None,
        extra_permissions: list[str] | None = None,
        policy: HostPolicy | None = None,
        journal_root: str | Path | None = None,
        caller: CallerIdentity | None = None,
        offline: bool | None = None,
        verbose: bool = False,
    ):
        self.root = registry_root_from_any(root)
        self.session_id = "sess_" + __import__("secrets").token_urlsafe(12)
        # The host is the authority.  ``policy`` is the only source of permission
        # grants; ``permissions`` on the session is the *narrowed* effective set.
        if policy is not None and permissions is not None:
            raise AuthorityError(
                "Pass either a host 'policy' or explicit 'permissions', not both.",
                details={"detail_code": "POLICY_AMBIGUOUS"},
            )
        if policy is None:
            if permissions is None:
                # No statement from the host: fail safe to the narrowest useful set.
                policy = HostPolicy.restrictive(label="implicit-restrictive")
            else:
                base = PermissionSet.from_iterable(permissions)
                if extra_permissions:
                    for perm in extra_permissions:
                        base.add(perm)
                policy = HostPolicy.legacy(base)
        self.policy = policy
        if permissions is not None:
            requested = PermissionSet.from_iterable(permissions)
            if extra_permissions:
                for perm in extra_permissions:
                    requested.add(perm)
            outside = requested.without_covered_by(policy.authority)
            if outside:
                raise AuthorityError(
                    f"Session permissions exceed the host policy authority: {outside}.",
                    details={
                        "detail_code": "GRANT_EXCEEDS_AUTHORITY",
                        "outside_authority": outside,
                        "policy": policy.fingerprint,
                    },
                )
            # The session is the host's delegation boundary for this process.
            self.permissions = requested
        else:
            # No explicit session permissions: the session spans the whole authority
            # the host delegated.  Individual executions still start from their
            # profile's (narrower) ceiling.
            self.permissions = PermissionSet.from_iterable(policy.authority.granted)
        self.receipts = ReceiptLedger()
        # Host grants issued for this session; each one adds to every execution's
        # ceiling.  Only session.grant() can add here, and it enforces the policy's
        # grantable set.
        self.granted_permissions: set[str] = set()
        self.caller = caller or CallerIdentity()
        self.verbose = verbose
        self.offline = (not (Path(self.root) / "REGISTRY" / "index.json").exists()) if offline is None else offline
        self._registry: CapabilityRegistry | None = None
        self._lock = threading.RLock()
        self.executions: dict[str, Any] = {}
        journal_dir = Path(journal_root) if journal_root else Path(self.root) / DEFAULT_JOURNAL_ROOT
        self.journal_dir = journal_dir
        self.journal = Journal(journal_dir / "journal.jsonl")
        self.security_log = Journal(journal_dir / "security.log.jsonl")
        self.activation_receipts: dict[str, float] = {}
        self.executed_tool_calls = 0
        #: Lifecycle: a session is closed once, by the host, and afterwards every
        #: operation is refused.  This is what turns "the process ended" into an
        #: enforced revocation instead of a hope.
        self.closed = False
        self.closed_at: str | None = None
        self.close_reason = ""
        self._close_lock = threading.RLock()

    # -- registry ---------------------------------------------------------

    @property
    def registry(self) -> CapabilityRegistry:
        if self._registry is None:
            start = time.perf_counter()
            index_file = Path(self.root) / "REGISTRY" / "index.json"
            if self.offline or not index_file.exists():
                self._registry = CapabilityRegistry.build(self.root)
                self.journal.write(
                    "registry.built_offline",
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                    components=len(self._registry),
                )
            else:
                self._registry = CapabilityRegistry.load(self.root)
                self._integrity_fail_closed()
        return self._registry

    def _integrity_fail_closed(self) -> None:
        """If the index is inconsistent with the filesystem, refuse to serve it."""
        reg = self._registry
        assert reg is not None
        health = reg.validate()
        if not health["ok"]:
            self.journal.write("registry.integrity_failure", drift=health["drift"], errors=health["errors"])
            raise RegistryError(
                "Registry integrity check failed: the index does not match the component files. "
                "Run `bin/pspec registry rebuild` (drift: "
                + "; ".join(health["drift"][:5])
                + ")",
                details={"drift": health["drift"], "errors": health["errors"]},
            )

    def rebuild_registry(self) -> dict[str, Any]:
        start = time.perf_counter()
        self._registry = CapabilityRegistry.build(self.root)
        data = {
            "components": len(self._registry),
            "generated_at": self._registry.meta.get("generated_at"),
            "duration_ms": round((time.perf_counter() - start) * 1000, 2),
        }
        self.journal.write("registry.rebuilt", **data)
        return data

    def registry_info(self) -> dict[str, Any]:
        reg = self.registry
        return {
            "root": str(self.root),
            "spec_version": SPEC_VERSION,
            "runtime_version": RUNTIME_VERSION,
            "format": reg.meta.get("format"),
            "generated_at": reg.meta.get("generated_at"),
            "components": len(reg),
            "by_type": reg.stats.get("by_type", {}),
            "by_category": reg.stats.get("by_category", {}),
            "integrity_ok": reg.integrity.get("ok", True),
            "offline": self.offline,
        }

    # -- lifecycle --------------------------------------------------------

    def _require_open(self, *, operation: str) -> None:
        if self.closed:
            raise SessionClosedError(self.session_id, operation=operation)

    @property
    def is_open(self) -> bool:
        return not self.closed

    def close(self, reason: str = "host-close") -> dict[str, Any]:
        """Revoke the session: executions, receipts and further operations.

        Order is deliberate and each step is journalled:

        1. mark closed (from here on, new operations fail closed);
        2. close every execution still open -- which unloads components and
           revokes their receipts;
        3. revoke any receipt that outlived its execution;
        4. seal both journals, writing integrity digests of what they contain.

        Closing is idempotent.  A host calls this when the agent's turn ends;
        nothing an agent can send reopens the session.
        """
        with self._close_lock:
            if self.closed:
                return {
                    "session_id": self.session_id,
                    "closed": True,
                    "already_closed": True,
                    "closed_at": self.closed_at,
                }
            self.closed = True
            self.close_reason = reason
            self.closed_at = utc_now_iso()
            closed_executions: list[str] = []
            receipts_revoked = 0
            for execution_id in list(self.executions):
                execution = self.executions[execution_id]
                try:
                    summary = execution.close(reason=f"session-closed: {reason}")
                    closed_executions.append(execution_id)
                    receipts_revoked += int(summary.get("receipts_revoked") or 0)
                except Exception as exc:  # noqa: BLE001 - close must not abort
                    self.security_log.write(
                        "session.execution_close_failed",
                        execution_id,
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
            for execution_id in list(self.executions):
                receipts_revoked += self.receipts.revoke_execution(execution_id)
            self.executions.clear()
            summary = {
                "session_id": self.session_id,
                "closed": True,
                "closed_at": self.closed_at,
                "reason": reason,
                "executions_closed": sorted(closed_executions),
                "receipts_revoked": receipts_revoked,
                "tool_calls_executed": self.executed_tool_calls,
            }
            self.journal.write("session.closed", **summary)
            summary["journal_seal"] = self.seal_journals()
            return summary

    def seal_journals(self) -> dict[str, Any]:
        """Write an integrity digest of both journals (see Journal.seal)."""
        return {
            "journal": self.journal.seal(),
            "security_log": self.security_log.seal(),
        }

    def __enter__(self) -> "PersonalSetupSession":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close(reason="context-exit")

    # -- executions -------------------------------------------------------

    def start_execution(self, task_text: str, **kwargs: Any) -> Any:
        """Open a scoped execution for a task.  See execution.start_execution."""
        from .execution import start_execution

        self._require_open(operation="start_execution")
        return start_execution(self, task_text, **kwargs)

    def new_execution_id(self) -> str:
        return f"exec.{int(time.time() * 1000)}.{len(self.executions) + 1}"

    def register_execution(self, execution: Any) -> None:
        with self._lock:
            self.executions[execution.execution_id] = execution

    def get_execution(self, execution_id: str) -> Any:
        self._require_open(operation="get_execution")
        try:
            return self.executions[execution_id]
        except KeyError:
            raise PersonalSetupError(
                "UNKNOWN_EXECUTION",
                f"Execution {execution_id!r} does not exist in this session.",
                {"execution_id": execution_id},
            ) from None

    def register_receipt(self, component_id: str, execution_id: str) -> None:
        self.activation_receipts[component_id] = time.time()
        self.journal.write("receipt.issued", execution_id, component=component_id)

    def has_receipt(self, component_id: str) -> bool:
        return component_id in self.activation_receipts

    # -- authority --------------------------------------------------------

    @property
    def authority(self) -> PermissionSet:
        """The host policy ceiling, for callers that need to reason about it."""
        return self.policy.authority

    def grant(self, permissions: list[str], *, purpose: str, execution_id: str = "") -> PermissionSet:
        """Explicit, host-authorised grant.

        This is the *only* way extra authority enters a session.  It must be
        called by host code with a stated purpose; the request is checked against
        the policy's ``grantable`` set and journalled either way.
        """
        self._require_open(operation="grant")
        try:
            granted = self.policy.grant(
                permissions, purpose=purpose, execution_id=execution_id
            )
        except AuthorityError as exc:
            self.security_log.write(
                "authority.grant_refused",
                execution_id,
                requested=sorted(set(permissions)),
                purpose=purpose,
                detail_code=exc.details.get("detail_code"),
            )
            raise
        self.granted_permissions |= set(granted.granted)
        self.journal.write(
            "authority.granted",
            execution_id,
            permissions=sorted(granted.granted),
            purpose=purpose,
            policy=self.policy.fingerprint,
        )
        return granted

    def issue_discovery_receipt(self, **kwargs: Any) -> Any:
        return self.receipts.issue(session_id=self.session_id, **kwargs)

    def stats(self) -> dict[str, Any]:
        reg = self.registry
        return {
            "registry_components": len(reg),
            "executions": len(self.executions),
            "tool_calls_executed": self.executed_tool_calls,
            "journal": self.journal.stats(),
            "security": self.security_log.stats(),
        }

    # -- info -------------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        """Machine-readable description used by the Agent Integration Contract."""
        return {
            "spec_version": SPEC_VERSION,
            "runtime_version": RUNTIME_VERSION,
            "repository": str(self.root),
            "entrypoints": {
                "cli": "bin/pspec",
                "python": "from personal_setup import open_session",
                "json_schema": "REGISTRY/schema/component.v1.schema.json",
                "contract": "DOCUMENTATION/AGENT_CONTRACT.md",
            },
            "capabilities": [
                "registry.query",
                "discovery",
                "selection",
                "dynamic-loading",
                "dependency-resolution",
                "execution-isolation",
                "permissions",
                "audit-journal",
                "controlled-tools",
            ],
            "permission_domains": [
                "component", "filesystem", "web", "browser", "network", "tools",
                "secret", "shell", "task", "execution",
            ],
            "default_permissions": sorted(DEFAULT_EXECUTION_PERMISSIONS),
            "session_id": self.session_id,
            "authority": self.policy.to_dict(),
            "effective_permissions": sorted(self.permissions.granted),
        }


#: The session returned by the most recent :func:`open_session` call.
#:
#: This is a convenience for single-session hosts (the CLI, the demo runner),
#: not a secret and not an authority: it is plain module state, so a library
#: caller that keeps its own reference is unaffected by another caller opening
#: a session.  A closed session stays in this slot on purpose -- better an
#: explicit ``SESSION_CLOSED`` than silently opening a new one behind the
#: caller's back.
_ACTIVE_SESSION: PersonalSetupSession | None = None


def open_session(root: str | Path | None = None, **kwargs: Any) -> PersonalSetupSession:
    global _ACTIVE_SESSION
    session = PersonalSetupSession(root, **kwargs)
    _ACTIVE_SESSION = session
    return session


def current_session() -> PersonalSetupSession:
    global _ACTIVE_SESSION
    if _ACTIVE_SESSION is None:
        _ACTIVE_SESSION = PersonalSetupSession()
    return _ACTIVE_SESSION


def close_session() -> dict[str, Any] | None:
    """Close the module-level session, if one was opened here."""
    if _ACTIVE_SESSION is None:
        return None
    return _ACTIVE_SESSION.close(reason="close_session()")
