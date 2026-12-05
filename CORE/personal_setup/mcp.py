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
import os
from dataclasses import dataclass
from typing import Any, Callable

from .discovery import Candidate
from .errors import PersonalSetupError
from .execution import Execution, start_execution
from .permissions import DEFAULT_EXECUTION_PERMISSIONS
from .registry import FilterSpec, compact_view
from .session import PersonalSetupSession, open_session
from .util import RUNTIME_VERSION, SPEC_VERSION

# Permission profiles let a host grant narrow defaults per role.
PERMISSION_PROFILES: dict[str, list[str]] = {
    "default": list(DEFAULT_EXECUTION_PERMISSIONS),
    "analyst": ["component:read", "execution:manage", "task:intent", "web:search", "data:read"],
    "builder": [
        "component:read",
        "component:activate",
        "execution:manage",
        "task:intent",
        "filesystem:read",
        "filesystem:write",
        "tools:execute",
        "code:execute",
    ],
    "operator": [
        "component:read",
        "component:activate",
        "execution:manage",
        "task:intent",
        "filesystem:read",
        "filesystem:write",
        "network:http",
        "tools:execute",
        "shell:execute",
    ],
    "readonly": ["component:read", "task:intent"],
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
    def __init__(self, session: PersonalSetupSession | None = None, *, root: str | None = None):
        self.session = session or open_session(root)
        self.discovery_receipts: dict[str, set[str]] = {}
        self.ops: dict[str, Operation] = {}
        self._register_ops()

    # -- helpers ----------------------------------------------------------

    def _execution(self, execution_id: str) -> Execution:
        return self.session.get_execution(execution_id)

    def _record_receipts(self, execution_id: str, ids: list[str]) -> None:
        self.discovery_receipts.setdefault(execution_id, set()).update(ids)

    def _require_receipts(self, execution_id: str, ids: list[str]) -> None:
        # A host that spawns one process per call cannot carry in-memory receipts;
        # it must opt in explicitly via PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION.
        # The waiver is recorded in the journal so it is never silent.
        if os.environ.get("PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION") == "1":
            self.session.journal.write(
                "contract.receipts_waived",
                execution_id,
                components=ids,
                reason="host opted in via PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION",
            )
            return
        seen = self.discovery_receipts.get(execution_id, set())
        missing = [i for i in ids if i not in seen]
        if missing:
            from .errors import ScopeViolationError

            raise ScopeViolationError(
                "Activation refused: these components were not returned by discovery in this session: "
                f"{missing}. Run ps_discover/ps_select first.",
                details={
                    "detail_code": "ACTIVATION_WITHOUT_DISCOVERY",
                    "execution_id": execution_id,
                    "missing": missing,
                },
            )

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
            "Analyse a task description and return scored capability candidates (metadata only). "
            "Does not load instructions. Start a task with this.",
            {
                "type": "object",
                "required": ["task"],
                "additionalProperties": False,
                "properties": {
                    "task": {"type": "string", "minLength": 3},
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
            "Reduce discovery candidates to a founded selection (permission-aware). Returns the "
            "selection with reasons and rejections.",
            {
                "type": "object",
                "required": ["execution_id", "candidate_ids"],
                "additionalProperties": False,
                "properties": {
                    "execution_id": {"type": "string"},
                    "candidate_ids": {"type": "array", "items": {"type": "string"}},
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
            "only when justified. Components must have been discovered first.",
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

    def handle(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = params or {}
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
            return op.handler(**params)
        except PersonalSetupError as exc:
            return _err(exc)

    def handle_json(self, request: str) -> str:
        try:
            payload = json.loads(request)
        except json.JSONDecodeError as exc:
            return json.dumps(
                {"ok": False, "error": {"code": "INVALID_JSON", "message": str(exc)}}, ensure_ascii=False
            )
        method = payload.get("method", "")
        params = payload.get("params") or {}
        return json.dumps(self.handle(method, params), ensure_ascii=False, default=str)

    # -- operations -------------------------------------------------------

    def ps_describe(self) -> dict[str, Any]:
        info = self.session.registry_info()
        return _ok(
            {
                "personal_setup": info,
                "session": self.session.describe(),
                "permission_profiles": PERMISSION_PROFILES,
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
        result = discover(self.session.registry, spec, limit=limit, types=types)
        payload = result.to_dict()
        payload["discovery_ref"] = f"discovery.{result.task.task_id}"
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
        base = PERMISSION_PROFILES.get(profile)
        if base is None:
            raise PersonalSetupError("UNKNOWN_PROFILE", f"Unknown permission profile {profile!r}.")
        extra = list(permissions or [])
        perms = sorted(set(base) | set(extra))
        execution = start_execution(
            self.session,
            task,
            explicit={"capabilities": capabilities or [], "categories": categories or []},
            permissions=perms,
            permissions_profile=profile,
            notes=notes,
        )
        return _ok(
            {
                "execution_id": execution.execution_id,
                "task": execution.task.to_dict(),
                "permissions": execution.permissions.to_dict(),
                "next": ["ps_discover", "ps_select", "ps_plan", "ps_activate", "ps_read", "ps_close"],
            }
        )

    def ps_select(
        self,
        execution_id: str,
        candidate_ids: list[str],
        types: list[str] | None = None,
        categories: list[str] | None = None,
        max_components: int = 20,
    ) -> dict[str, Any]:
        execution = self._execution(execution_id)
        candidates = [
            Candidate(id=cid, type="", category="", score=0.0)
            for cid in candidate_ids
            if cid in self.session.registry
        ]
        unknown = [cid for cid in candidate_ids if cid not in self.session.registry]
        result = execution.select(
            candidates, types=types, categories=categories, max_components=max_components
        )
        self._record_receipts(execution_id, [s["id"] for s in result.selected])
        return _ok(
            {
                "selection": result.to_dict(),
                "unknown_ids": unknown,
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
        self._require_receipts(execution_id, component_ids)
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
