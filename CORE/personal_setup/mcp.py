"""MCP-compatible facade.

An MCP host (Claude Desktop, an OpenAI-compatible client, a local agent
framework, or plain code) can expose the tools below with any model.  This is
what makes the runtime model-agnostic: the model never receives the whole
library, it receives ~9 tool definitions and calls them.

The facade adds a layer of enforcement on top of the core execution:

- ``ps_activate`` requires that every requested component appeared in a prior
  discovery/selection response **in the same session** (activation receipts);
- tool results are JSON-serialisable and instruction-free until the caller asks
  for ``ps_read`` on an active component;
- every refusal is returned as ``{"ok": false, "error": {...}}`` with a stable
  code and is written to the security journal.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from .discovery import Candidate, DiscoveryResult
from .errors import AuthorityError, ReceiptError, ScopeViolationError, PersonalSetupError
from .execution import Execution, start_execution
from .policy import PERMISSION_PROFILES as PROFILE_MAP, HostPolicy
from .registry import FilterSpec, compact_view
from .session import PersonalSetupSession, open_session
from .util import RUNTIME_VERSION, SPEC_VERSION

# Permission profiles are *ceilings*, not grants.  Selecting a profile only ever
# narrows what the host policy already allows; it can never add authority.
# ``mcp.PERMISSION_PROFILES`` is the single source of truth and is defined in
# policy.py so the MCP surface, the CLI and the library share it.
PERMISSION_PROFILES: dict[str, list[str]] = {
    name: sorted(perms) for name, perms in PROFILE_MAP.items()
}


def _ok(payload: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, **payload}


def _err(exc: PersonalSetupError) -> dict[str, Any]:
    return {"ok": False, "error": exc.to_dict()}


@dataclass
class Operation:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., dict[str, Any]]

    def manifest(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


class McpFacade:
    """Agent-facing surface.

    The facade holds *no* authority of its own: every permission decision is
    delegated to the session's :class:`HostPolicy`, and every selection is bound
    to a receipt the runtime minted during discovery.  Callers supply ``session``
    (built by host code with a policy) or ``root`` plus an explicit ``policy``.
    """

    def __init__(
        self,
        session: PersonalSetupSession | None = None,
        *,
        root: str | None = None,
        policy: HostPolicy | None = None,
    ):
        if session is None:
            if policy is not None:
                session = open_session(root, policy=policy)
            else:
                # Fail safe: no host policy supplied means the restrictive default.
                session = open_session(root)
        self.session = session
        self.ops: dict[str, Operation] = {}
        self._register_ops()

    # -- helpers ----------------------------------------------------------

    def _execution(self, execution_id: str) -> Execution:
        return self.session.get_execution(execution_id)

    def _module_permissions(self) -> dict[str, Any]:
        """The session's authority, for agent introspection (read-only)."""
        return {
            "policy": self.session.policy.to_dict(),
            "session_permissions": self.session.permissions.to_dict(),
            "profiles": PERMISSION_PROFILES,
            "note": (
                "Profiles are ceilings. An execution may narrow them; it can never "
                "exceed the host policy. Extra permissions require host-side "
                "policy.grant(...)."
            ),
        }

    # -- operation registration ------------------------------------------

    def _register_ops(self) -> None:
        self._add(
            "ps_describe",
            "Describe the Personal Setup deployment: versions, entrypoints, available tools, "
            "permission domains and the integration contract location. Call this first.",
            {"type": "object", "properties": {}, "additionalProperties": False},
            self.ps_describe,
        )
        self._add(
            "ps_registry_query",
            "Query component metadata without loading instructions. Filter by type, category, "
            "capability, tags, status or free text. Returns compact metadata only.",
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "type": {"type": "string", "enum": ["agent", "skill", "tool", "workflow", "rule"]},
                    "category": {"type": "string"},
                    "capability": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "status": {"type": "string"},
                    "text": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                },
            },
            self.ps_registry_query,
        )
        self._add(
            "ps_discover",
            "Analyse a task description and return scored capability candidates (metadata only) "
            "plus a discovery_receipt. Does not load instructions. Requires an execution.",
            {
                "type": "object",
                "required": ["task", "execution_id"],
                "additionalProperties": False,
                "properties": {
                    "task": {"type": "string", "minLength": 3},
                    "execution_id": {"type": "string", "minLength": 1},
                    "capabilities": {"type": "array", "items": {"type": "string"}},
                    "categories": {"type": "array", "items": {"type": "string"}},
                    "intents": {"type": "array", "items": {"type": "string"}},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "types": {"type": "array", "items": {"type": "string"}},
                },
            },
            self.ps_discover,
        )
        self._add(
            "ps_start_execution",
            "Open a scoped execution for a task. Returns an execution_id and the permission set "
            "the execution holds. All subsequent activation happens inside this scope.",
            {
                "type": "object",
                "required": ["task"],
                "additionalProperties": False,
                "properties": {
                    "task": {"type": "string", "minLength": 3},
                    "capabilities": {"type": "array", "items": {"type": "string"}},
                    "categories": {"type": "array", "items": {"type": "string"}},
                    "permissions": {"type": "array", "items": {"type": "string"}},
                    "profile": {"type": "string", "enum": sorted(PERMISSION_PROFILES)},
                    "notes": {"type": "string"},
                },
            },
            self.ps_start_execution,
        )
        self._add(
            "ps_select",
            "Reduce a discovery's candidates to a founded selection (permission-aware). Pass the "
            "discovery_receipt returned by ps_discover; ids not in that discovery are rejected.",
            {
                "type": "object",
                "required": ["execution_id", "candidate_ids", "discovery_receipt"],
                "additionalProperties": False,
                "properties": {
                    "execution_id": {"type": "string"},
                    "candidate_ids": {"type": "array", "items": {"type": "string"}},
                    "discovery_receipt": {"type": "string", "minLength": 1},
                    "types": {"type": "array", "items": {"type": "string"}},
                    "categories": {"type": "array", "items": {"type": "string"}},
                    "max_components": {"type": "integer", "minimum": 1, "maximum": 50},
                },
            },
            self.ps_select,
        )
        self._add(
            "ps_plan",
            "Dry-run dependency resolution for a set of components (no loading). Returns the "
            "activation order, missing dependencies, cycles and optional dependencies.",
            {
                "type": "object",
                "required": ["execution_id", "component_ids"],
                "additionalProperties": False,
                "properties": {
                    "execution_id": {"type": "string"},
                    "component_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
            self.ps_plan,
        )
        self._add(
            "ps_activate",
            "Activate components in an execution: verifies permissions, resolves required and "
            "conditional dependencies, and loads only those files. Optional dependencies load "
            "only when justified. Components must have been presented by a completed "
            "discovery in this execution (ps_discover/ps_select).",
            {
                "type": "object",
                "required": ["execution_id", "component_ids"],
                "additionalProperties": False,
                "properties": {
                    "execution_id": {"type": "string"},
                    "component_ids": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                    "include_optional_justified_by": {
                        "type": "object",
                        "additionalProperties": {"type": "string", "minLength": 3},
                    },
                },
            },
            self.ps_activate,
        )
        self._add(
            "ps_read",
            "Return the instructions of an ACTIVE component (optionally one section). Refused for "
            "components that are only discovered.",
            {
                "type": "object",
                "required": ["execution_id", "component_id"],
                "additionalProperties": False,
                "properties": {
                    "execution_id": {"type": "string"},
                    "component_id": {"type": "string"},
                    "section": {"type": "string"},
                },
            },
            self.ps_read,
        )
        self._add(
            "ps_list_active",
            "List the components active in an execution, their reasons, capabilities and imports.",
            {
                "type": "object",
                "required": ["execution_id"],
                "additionalProperties": False,
                "properties": {
                    "execution_id": {"type": "string"},
                    "detail": {"type": "string", "enum": ["brief", "full"]},
                },
            },
            self.ps_list_active,
        )
        self._add(
            "ps_tools",
            "List the callable tools exposed by active components, with their JSON input schemas.",
            {
                "type": "object",
                "required": ["execution_id"],
                "additionalProperties": False,
                "properties": {"execution_id": {"type": "string"}},
            },
            self.ps_tools,
        )
        self._add(
            "ps_call_tool",
            "Invoke an active tool. Requires tools:execute. Arguments are validated against the "
            "tool's declared input schema before the handler runs.",
            {
                "type": "object",
                "required": ["execution_id", "name"],
                "additionalProperties": False,
                "properties": {
                    "execution_id": {"type": "string"},
                    "name": {"type": "string"},
                    "arguments": {"type": "object"},
                },
            },
            self.ps_call_tool,
        )
        self._add(
            "ps_status",
            "Execution status: counters (loaded, ignored, duplicates, denials), timings and audit "
            "trail summary.",
            {
                "type": "object",
                "required": ["execution_id"],
                "additionalProperties": False,
                "properties": {"execution_id": {"type": "string"}},
            },
            self.ps_status,
        )
        self._add(
            "ps_session_info",
            "Describe the current session: id, open/closed state, the host policy it is "
            "bound to, effective permissions, and execution/receipt counts. Read-only.",
            {"type": "object", "properties": {}, "additionalProperties": False},
            self.ps_session_info,
        )
        self._add(
            "ps_end_session",
            "End the session: closes every open execution, revokes all discovery receipts "
            "and refuses every later call with SESSION_CLOSED. Call this when the work is "
            "finished; it is the only way to release the session's authority.",
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"reason": {"type": "string"}},
            },
            self.ps_end_session,
        )
        self._add(
            "ps_close",
            "Close an execution: revokes every active component and seals the audit trail. All "
            "further operations on this execution are refused.",
            {
                "type": "object",
                "required": ["execution_id"],
                "additionalProperties": False,
                "properties": {
                    "execution_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
            },
            self.ps_close,
        )

    def _add(self, name: str, description: str, schema: dict[str, Any], handler: Callable[..., dict[str, Any]]) -> None:
        self.ops[name] = Operation(name, description, schema, handler)

    # -- manifests --------------------------------------------------------

    def manifest(self) -> dict[str, Any]:
        return {
            "name": "personal-setup",
            "version": RUNTIME_VERSION,
            "spec_version": SPEC_VERSION,
            "description": (
                "Modular capability library for AI agents. Discover, select, load and control "
                "capabilities on demand. Everything available; nothing activated needlessly."
            ),
            "tools": [self.ops[name].manifest() for name in sorted(self.ops)],
            "contract": "DOCUMENTATION/AGENT_CONTRACT.md",
        }

    # -- dispatch ---------------------------------------------------------

    def handle(self, method: Any, params: Any = None) -> dict[str, Any]:
        """Dispatch one operation.

        The facade is the process boundary, so nothing it receives is trusted:
        ``method`` must be a string and ``params`` a mapping.  A malformed
        envelope is answered with a structured error, never with an exception
        escaping to the transport (an agent that can crash the server by sending
        ``method: []`` has found a denial-of-service primitive).
        """
        if not isinstance(method, str) or not method.strip():
            return {
                "ok": False,
                "error": {
                    "code": "INVALID_METHOD",
                    "message": "Request field 'method' must be a non-empty string.",
                    "details": {"type": type(method).__name__},
                },
            }
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return {
                "ok": False,
                "error": {
                    "code": "INVALID_PARAMS",
                    "message": "Request field 'params' must be a JSON object.",
                    "details": {"type": type(params).__name__},
                },
            }
        try:
            op = self.ops.get(method)
            if op is None:
                return {
                    "ok": False,
                    "error": {
                        "code": "UNKNOWN_METHOD",
                        "message": f"Unknown method {method!r}.",
                        "details": {"available": sorted(self.ops)},
                    },
                }
            errors = _validate_params(params, op.input_schema)
            if errors:
                return {
                    "ok": False,
                    "error": {
                        "code": "INVALID_PARAMS",
                        "message": f"Invalid parameters for {method}: {errors}",
                        "details": {"errors": errors},
                    },
                }
            # A closed session refuses everything, on every surface.  The one
            # exception is the read-only introspection op, so a caller can still
            # learn *why* it is being refused.
            if getattr(self.session, "closed", False) and method != "ps_session_info":
                return {
                    "ok": False,
                    "error": {
                        "code": "SESSION_CLOSED",
                        "message": (
                            "This session has been closed; it accepts no further "
                            "operations. Open a new session to continue."
                        ),
                        "details": {
                            "detail_code": "SESSION_CLOSED",
                            "session_id": self.session.session_id,
                            "closed_at": self.session.closed_at,
                            "method": method,
                        },
                    },
                }
            return op.handler(**params)
        except PersonalSetupError as exc:
            return _err(exc)
        except Exception as exc:  # noqa: BLE001 - the facade must not leak crashes
            # A defect in the runtime is still answered as data: the caller gets
            # a stable code, the journal gets the fact, and the process survives.
            try:
                self.session.security_log.write(
                    "mcp.internal_error",
                    method=method,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
            except Exception:  # pragma: no cover - journal unavailable
                pass
            return {
                "ok": False,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": f"The runtime failed to complete {method!r}.",
                    "details": {"error_type": type(exc).__name__},
                },
            }

    def handle_json(self, request: str) -> str:
        try:
            payload = json.loads(request)
        except (json.JSONDecodeError, TypeError) as exc:
            return json.dumps(
                {"ok": False, "error": {"code": "INVALID_JSON", "message": str(exc)}},
                ensure_ascii=False,
            )
        if not isinstance(payload, dict):
            return json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "INVALID_REQUEST",
                        "message": "A request must be a JSON object with 'method' and 'params'.",
                        "details": {"type": type(payload).__name__},
                    },
                },
                ensure_ascii=False,
            )
        return json.dumps(
            self.handle(payload.get("method"), payload.get("params")),
            ensure_ascii=False,
            default=str,
        )

    # -- operations -------------------------------------------------------

    def ps_describe(self) -> dict[str, Any]:
        info = self.session.registry_info()
        return _ok(
            {
                "personal_setup": info,
                "session": self.session.describe(),
                "permission_profiles": PERMISSION_PROFILES,
                "authority": self._module_permissions(),
                "tools_available": sorted(self.ops),
            }
        )

    def ps_registry_query(
        self,
        type: str | None = None,
        category: str | None = None,
        capability: str | None = None,
        tags: list[str] | None = None,
        status: str | None = None,
        text: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        spec = FilterSpec(
            type=type, category=category, capability=capability,
            tags=tags, status=status, text=text,
        )
        results = self.session.registry.search(spec)[: max(1, min(limit, 100))]
        return _ok(
            {
                "total_matching": len(results),
                "components": [compact_view(c) for c in results],
                "stats": self.session.registry.stats.get("by_type", {}),
            }
        )

    def ps_discover(
        self,
        task: str,
        execution_id: str = "",
        capabilities: list[str] | None = None,
        categories: list[str] | None = None,
        intents: list[str] | None = None,
        limit: int = 25,
        types: list[str] | None = None,
    ) -> dict[str, Any]:
        from .task import HeuristicTaskAnalyzer
        from .discovery import discover

        spec = HeuristicTaskAnalyzer().analyze(
            task,
            {"capabilities": capabilities or [], "categories": categories or [], "intents": intents or []},
        )
        if not execution_id:
            raise PersonalSetupError(
                "EXECUTION_REQUIRED",
                "ps_discover must be called inside an execution so the discovery can be "
                "identified and receipted. Call ps_start_execution first.",
            )
        execution = self._execution(execution_id)
        result = execution.discover(
            text=task, explicit={"capabilities": capabilities or [], "categories": categories or [], "intents": intents or []},
            limit=limit, types=types,
        )
        payload = result.to_dict()
        payload["execution_id"] = execution_id
        payload["next"] = "ps_select"
        return _ok(payload)

    def ps_start_execution(
        self,
        task: str,
        capabilities: list[str] | None = None,
        categories: list[str] | None = None,
        permissions: list[str] | None = None,
        profile: str = "default",
        notes: str = "",
    ) -> dict[str, Any]:
        """Open an execution.

        ``profile`` and ``permissions`` are **requests**, not grants:

        - the profile is a ceiling chosen from those the host allows;
        - ``permissions`` may only list what is already inside that ceiling;
        - anything else is refused with ``PERMISSION_CEILING_EXCEEDED`` and the
          execution is not created.

        There is deliberately no argument that *adds* authority: only host code
        can do that, through ``session.policy.grant(...)``.
        """
        if not self.session.policy.allows_profile(profile):
            raise AuthorityError(
                f"Profile {profile!r} is not permitted by this host policy.",
                details={
                    "detail_code": "PROFILE_NOT_PERMITTED",
                    "profile": profile,
                    "allowed": sorted(self.session.policy.allow_profiles),
                },
            )
        extra = list(permissions or [])
        execution = start_execution(
            self.session,
            task,
            explicit={"capabilities": capabilities or [], "categories": categories or []},
            permissions=None if not extra else extra,
            permissions_profile=profile,
            notes=notes,
        )
        return _ok(
            {
                "execution_id": execution.execution_id,
                "task": execution.task.to_dict(),
                "permissions": execution.permissions.to_dict(),
                "ceiling": sorted(execution.permission_ceiling.granted),
                "profile": profile,
                "next": ["ps_discover", "ps_select", "ps_plan", "ps_activate", "ps_read", "ps_close"],
            }
        )

    def ps_select(
        self,
        execution_id: str,
        candidate_ids: list[str],
        discovery_receipt: str = "",
        types: list[str] | None = None,
        categories: list[str] | None = None,
        max_components: int = 20,
    ) -> dict[str, Any]:
        """Select from the candidates a specific discovery produced.

        ``candidate_ids`` is a filter over the receipt's presented set, never a
        way to introduce a component: an id that discovery did not return is
        reported in ``unknown_ids``/``not_presented`` and cannot be selected.
        """
        execution = self._execution(execution_id)
        if not discovery_receipt:
            raise ReceiptError(
                "ps_select requires 'discovery_receipt' from a ps_discover call in this "
                "execution. Selecting from raw ids is not supported.",
                details={"detail_code": "RECEIPT_REQUIRED", "execution_id": execution_id},
            )
        receipt = self.session.receipts.verify(
            discovery_receipt,
            execution_id=execution_id,
            session_id=self.session.session_id,
            consume=False,
        )
        presented = set(receipt.component_ids)
        requested = list(candidate_ids or [])
        not_presented = [cid for cid in requested if cid not in presented]
        # ``candidate_ids`` is the agent's *choice of ids*, nothing more.  The
        # runtime supplies type/category/score/reasons from the payload it stored
        # with this receipt, so the selection filters, the relevance floor and the
        # weak-match rejection all operate on the original discovery data.  This
        # method must never construct a Candidate carrying fields of its own.
        requested = [cid for cid in requested if cid in presented]
        if not requested:
            raise ReceiptError(
                "None of the requested ids were presented by that discovery.",
                details={
                    "detail_code": "CANDIDATE_NOT_DISCOVERED",
                    "execution_id": execution_id,
                    "not_presented": not_presented,
                    "presented_sample": sorted(presented)[:10],
                },
            )
        if not_presented:
            self.session.security_log.write(
                "security.selection_rejected",
                execution_id,
                detail_code="CANDIDATE_NOT_DISCOVERED",
                rejected=not_presented,
                receipt=discovery_receipt,
            )
        result = execution.select(
            None,  # no caller-supplied candidates: select() resolves them by id
            requested=requested,
            types=types,
            categories=categories,
            max_components=max_components,
            discovery_receipt=discovery_receipt,
        )
        return _ok(
            {
                "selection": result.to_dict(),
                "not_presented": not_presented,
                "selected_ids": [s["id"] for s in result.selected],
            }
        )

    def ps_plan(self, execution_id: str, component_ids: list[str]) -> dict[str, Any]:
        execution = self._execution(execution_id)
        result = execution.plan(component_ids)
        return _ok(result.to_dict())

    def ps_activate(
        self,
        execution_id: str,
        component_ids: list[str],
        include_optional_justified_by: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        execution = self._execution(execution_id)
        # Activation is bound to a *verified* discovery: the component must have
        # been presented by a discovery whose receipt this execution consumed.
        missing = [cid for cid in component_ids if cid not in execution.discovered_components]
        if missing:
            raise ScopeViolationError(
                "Activation refused: these components were not presented by a completed "
                f"discovery in execution {execution_id}: {missing}. Run ps_discover and "
                "ps_select first.",
                details={
                    "detail_code": "ACTIVATION_WITHOUT_DISCOVERY",
                    "execution_id": execution_id,
                    "missing": missing,
                },
            )
        summary = execution.activate(
            component_ids, include_optional_justified_by=include_optional_justified_by
        )
        return _ok(summary)

    def ps_read(self, execution_id: str, component_id: str, section: str | None = None) -> dict[str, Any]:
        execution = self._execution(execution_id)
        payload = execution.read(component_id, section=section)
        return _ok(payload)

    def ps_list_active(self, execution_id: str, detail: str = "brief") -> dict[str, Any]:
        execution = self._execution(execution_id)
        return _ok(execution.list_active(detail=detail))

    def ps_tools(self, execution_id: str) -> dict[str, Any]:
        execution = self._execution(execution_id)
        return _ok(execution.tool_manifest())

    def ps_call_tool(
        self, execution_id: str, name: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        execution = self._execution(execution_id)
        return _ok(execution.call_tool(name, arguments or {}))

    def ps_status(self, execution_id: str) -> dict[str, Any]:
        execution = self._execution(execution_id)
        return _ok(
            {
                "status": execution.status(),
                "metrics": execution.metrics(),
                "journal": self.session.journal.stats(execution_id),
            }
        )

    def ps_session_info(self) -> dict[str, Any]:
        # Deliberately callable on a closed session: it is the read-only answer
        # to "why is everything refusing me?".
        return _ok(
            {
                "session_id": self.session.session_id,
                "open": self.session.is_open,
                "closed_at": self.session.closed_at,
                "policy": self.session.policy.to_dict(),
                "effective_permissions": sorted(self.session.permissions.granted),
                "executions": sorted(self.session.executions),
                "receipts": self.session.receipts.stats(),
                "tool_calls_executed": self.session.executed_tool_calls,
            }
        )

    def ps_end_session(self, reason: str = "agent-finished") -> dict[str, Any]:
        """Irreversibly close the session.

        Refused if it is already closed (``SESSION_CLOSED``), so the caller gets
        a truthful answer instead of a silent no-op.
        """
        self.session._require_open(operation="ps_end_session")
        return _ok({"session": self.session.close(reason=reason)})

    def ps_close(self, execution_id: str, reason: str = "completed") -> dict[str, Any]:
        execution = self._execution(execution_id)
        summary = execution.close(reason=reason)
        return _ok({"closed": summary})


def _validate_params(params: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    from .metadata import SchemaValidator

    if not schema:
        return []
    try:
        return SchemaValidator(schema).validate(params)
    except Exception as exc:  # noqa: BLE001 - a broken tool schema fails closed
        return [f"schema could not be evaluated: {exc}"]
