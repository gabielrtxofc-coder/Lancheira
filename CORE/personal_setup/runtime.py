"""Process-wide runtime context for the capability library.

A :class:`PersonalSetupRuntime` is what an integrating agent (the *host*)
constructs once per process.  It owns:

- the registry (metadata catalogue) and its integrity state;
- the permission set the agent holds;
- the local journals (JSONL audit trail, kept inside the environment);
- the executions this process opened and their state.

The unit of work is a **task execution**, not a conversation.  Executions are
opened with :meth:`start_execution` and ended with ``execution.close()``, which
revokes everything the execution held.  The runtime itself is plain process
state: it has no conversational lifecycle, no timeouts and no session
management — see ADR-014.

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
)
from .journal import Journal
from .permissions import DEFAULT_EXECUTION_PERMISSIONS, PermissionSet
from .policy import HostPolicy, ReceiptLedger
from .registry import CapabilityRegistry
from .util import (
    RUNTIME_VERSION,
    SPEC_VERSION,
    registry_root_from_any,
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


class PersonalSetupRuntime:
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
        self.runtime_id = "rt_" + __import__("secrets").token_urlsafe(12)
        # The host is the authority.  ``policy`` is the only source of permission
        # grants; ``permissions`` on the runtime is the *narrowed* effective set.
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
                    f"Runtime permissions exceed the host policy authority: {outside}.",
                    details={
                        "detail_code": "GRANT_EXCEEDS_AUTHORITY",
                        "outside_authority": outside,
                        "policy": policy.fingerprint,
                    },
                )
            # The runtime is the host's delegation boundary for this process.
            self.permissions = requested
        else:
            # No explicit permissions: the runtime spans the whole authority
            # the host delegated.  Individual executions still start from their
            # profile's (narrower) ceiling.
            self.permissions = PermissionSet.from_iterable(policy.authority.granted)
        self.receipts = ReceiptLedger()
        # Host grants issued for this runtime; each one adds to every execution's
        # ceiling.  Only runtime.grant() can add here, and it enforces the policy's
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

    # -- journal integrity -------------------------------------------------

    def seal_journals(self) -> dict[str, Any]:
        """Write an integrity digest of both journals (see Journal.seal)."""
        return {
            "journal": self.journal.seal(),
            "security_log": self.security_log.seal(),
        }

    # -- executions -------------------------------------------------------

    def start_execution(self, task_text: str, **kwargs: Any) -> Any:
        """Open a scoped execution for a task.  See execution.start_execution."""
        from .execution import start_execution

        return start_execution(self, task_text, **kwargs)

    def new_execution_id(self) -> str:
        return f"exec.{int(time.time() * 1000)}.{len(self.executions) + 1}"

    def register_execution(self, execution: Any) -> None:
        with self._lock:
            self.executions[execution.execution_id] = execution

    def get_execution(self, execution_id: str) -> Any:
        try:
            return self.executions[execution_id]
        except KeyError:
            raise PersonalSetupError(
                "UNKNOWN_EXECUTION",
                f"Execution {execution_id!r} does not exist in this runtime.",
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

        This is the *only* way extra authority enters a runtime.  It must be
        called by host code with a stated purpose; the request is checked against
        the policy's ``grantable`` set and journalled either way.
        """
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
        return self.receipts.issue(runtime_id=self.runtime_id, **kwargs)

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
                "python": "from personal_setup import open_runtime",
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
            "runtime_id": self.runtime_id,
            "authority": self.policy.to_dict(),
            "effective_permissions": sorted(self.permissions.granted),
        }


#: The runtime returned by the most recent :func:`open_runtime` call.
#:
#: This is a convenience for single-runtime hosts (the CLI), not a secret and
#: not an authority: it is plain module state, so a library caller that keeps
#: its own reference is unaffected by another caller opening a runtime.
_ACTIVE_RUNTIME: PersonalSetupRuntime | None = None


def open_runtime(root: str | Path | None = None, **kwargs: Any) -> PersonalSetupRuntime:
    global _ACTIVE_RUNTIME
    runtime = PersonalSetupRuntime(root, **kwargs)
    _ACTIVE_RUNTIME = runtime
    return runtime


def current_runtime() -> PersonalSetupRuntime:
    global _ACTIVE_RUNTIME
    if _ACTIVE_RUNTIME is None:
        _ACTIVE_RUNTIME = PersonalSetupRuntime()
    return _ACTIVE_RUNTIME
