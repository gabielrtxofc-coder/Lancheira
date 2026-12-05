"""Execution: the enforced unit of scope.

Security model (read carefully)
-------------------------------
**Technically enforced by this runtime** (tests assert each item):

- components are activated only through :meth:`Execution.activate`, which
  checks permissions, resolves dependencies and loads from the index;
- instruction text is reachable only through :meth:`Execution.read`, which
  refuses non-active components and records the refusal as a security event;
- tool manifests list only active tools; tool invocations require both an
  active component and the ``tools:execute`` permission, and validate input
  against the manifest schema before the handler runs;
- requesting a component file outside the active set through the loader is
  refused (the loader is not exposed as a public API);
- every refusal raises :class:`ScopeViolationError` /
  :class:`PermissionDeniedError` with a machine-readable ``detail_code``;
- closing the execution revokes all active components; closed executions
  reject every operation.

**NOT enforced** (host-dependent — documented in LIMITATIONS.md):

- an agent that has direct filesystem access can still read any file, including
  components that are not active.  The runtime cannot stop that;
- an agent that owns an unrestricted shell has capabilities the runtime did not
  grant.  A host that wants real isolation must run the agent with an OS-level
  sandbox whose filesystem view contains only the active component files plus
  the runtime.
"""

from __future__ import annotations

import copy
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .discovery import Candidate, DiscoveryResult, discover, select
from .errors import (
    ExecutionClosedError,
    PermissionDeniedError,
    PersonalSetupError,
    ScopeViolationError,
)
from .loader import ComponentLoader, register_loader, unregister_loader
from .permissions import PermissionSet, enforce_activation
from .resolver import DependencyResolver, ResolutionResult
from .session import PersonalSetupSession
from .task import HeuristicTaskAnalyzer, TaskAnalyzer, TaskSpec

TOOL_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}
TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


@dataclass
class ActiveComponent:
    id: str
    kind: str  # requested | required | conditional | optional
    loaded_at: str
    load_count: int
    bytes_loaded: int
    reason: str
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "loaded_at": self.loaded_at,
            "bytes": self.bytes_loaded,
            "reason": self.reason,
        }


class Execution:
    def __init__(
        self,
        session: PersonalSetupSession,
        task: TaskSpec,
        *,
        execution_id: str | None = None,
        permissions: PermissionSet | None = None,
        permissions_profile: str = "default",
        analyzer: TaskAnalyzer | None = None,
        notes: str = "",
    ):
        if not session.permissions.holds("execution:manage"):
            raise PermissionDeniedError(
                "Caller lacks 'execution:manage'; cannot start an execution.",
                details={"detail_code": "MISSING_EXECUTE_PERMISSION", "permission": "execution:manage"},
            )
        self.session = session
        self.task = task
        self.execution_id = execution_id or session.new_execution_id()
        self.permissions = permissions or PermissionSet.from_iterable(session.permissions.granted)
        self.permissions_profile = permissions_profile
        self.notes = notes
        self.closed = False
        self._lock = threading.RLock()
        self.loader = ComponentLoader(session.registry, session.root)
        register_loader(self.loader)
        self.active: dict[str, ActiveComponent] = {}
        self.imports: dict[str, dict[str, Any]] = {}
        self.tool_invocations: list[dict[str, Any]] = []
        self.denials: list[dict[str, Any]] = []
        self.timings: dict[str, float] = {}
        self.counters: dict[str, int] = {
            "activations": 0,
            "components_loaded": 0,
            "components_reused": 0,
            "dependencies_resolved": 0,
            "optional_loaded": 0,
            "duplicates_prevented": 0,
            "denied_operations": 0,
            "imports": 0,
            "unloads": 0,
        }
        self.started_at = time.time()
        self._analyzer = analyzer or HeuristicTaskAnalyzer()
        session.register_execution(self)
        session.journal.write(
            "execution.started",
            self.execution_id,
            task=self.task.to_dict(),
            permissions=sorted(self.permissions.granted),
            permissions_profile=permissions_profile,
            caller=session.caller.to_dict(),
            notes=notes,
        )

    # -- internals --------------------------------------------------------

    def _require_open(self) -> None:
        if self.closed:
            self.session.security_log.write(
                "execution.closed_operation_attempt",
                self.execution_id,
                action="denied",
            )
            raise ExecutionClosedError(self.execution_id)

    def _deny(self, code: str, message: str, *, operation: str, component_id: str = "", **details: Any) -> None:
        record = {
            "detail_code": code,
            "operation": operation,
            "component_id": component_id,
            **details,
        }
        self.denials.append(record)
        self.counters["denied_operations"] += 1
        self.session.security_log.write(
            "security.denied",
            self.execution_id,
            code=code,
            operation=operation,
            component_id=component_id,
            **details,
        )
        self.session.journal.write(
            "operation.denied",
            self.execution_id,
            code=code,
            operation=operation,
            component_id=component_id,
            **details,
        )
        raise ScopeViolationError(message, details={**details, "detail_code": code, "operation": operation, "execution_id": self.execution_id})

    def _require_permission(self, perm: str, *, operation: str, component_id: str = "") -> None:
        if not self.permissions.holds(perm):
            self._deny(
                "PERMISSION_NOT_HELD",
                f"{operation} denied: permission {perm!r} is not held by this execution.",
                operation=operation,
                component_id=component_id,
                permission=perm,
            )

    def _require_active(self, component_id: str, *, operation: str) -> ActiveComponent:
        active = self.active.get(component_id)
        if active is None:
            known = component_id in self.session.registry
            code = "COMPONENT_NOT_ACTIVE" if known else "UNKNOWN_COMPONENT"
            self._deny(
                code,
                f"{operation} on {component_id!r} denied: the component is "
                + ("registered but not active" if known else "not registered")
                + " in this execution. Discovery does not grant activation.",
                operation=operation,
                component_id=component_id,
                registered=known,
            )
        return active

    # -- discovery & selection -------------------------------------------

    def _ensure_task_spec(self, text: str | None, explicit: dict[str, Any] | None) -> TaskSpec:
        if text and text != self.task.text:
            return self._analyzer.analyze(text, explicit)
        if explicit:
            merged = self._analyzer.analyze(self.task.text, explicit)
            return merged
        return self.task

    def discover(
        self,
        text: str | None = None,
        *,
        explicit: dict[str, Any] | None = None,
        limit: int = 25,
        min_score: float = 1.0,
        types: list[str] | None = None,
        category: str | None = None,
    ) -> DiscoveryResult:
        self._require_open()
        self._require_permission("component:read", operation="discover")
        spec = self._ensure_task_spec(text, explicit)
        started = time.perf_counter()
        result = discover(
            self.session.registry, spec, limit=limit, min_score=min_score, types=types, category=category
        )
        self.timings["discovery_ms"] = round((time.perf_counter() - started) * 1000, 2)
        self.session.journal.write(
            "task.discovered",
            self.execution_id,
            task_id=spec.task_id,
            considered=result.considered,
            candidates=[c.id for c in result.candidates],
            elapsed_ms=result.elapsed_ms,
        )
        return result

    def select(
        self,
        candidates: list[Candidate] | list[dict[str, Any]],
        *,
        ids: list[str] | None = None,
        types: list[str] | None = None,
        categories: list[str] | None = None,
        max_components: int = 20,
    ):
        self._require_open()
        self._require_permission("component:read", operation="select")
        if not candidates and (ids is None or not ids):
            raise PersonalSetupError(
                "EMPTY_SELECTION",
                "No candidates supplied; run discovery first and pass its candidates.",
                {"execution_id": self.execution_id},
            )
        result = select(
            self.session.registry,
            candidates,
            permissions=self.permissions,
            ids=ids,
            types=types,
            categories=categories,
            max_components=max_components,
        )
        self.session.journal.write(
            "task.selected",
            self.execution_id,
            selected=[s["id"] for s in result.selected],
            rejected=result.rejected,
            elapsed_ms=result.elapsed_ms,
        )
        return result

    # -- dependency preview ----------------------------------------------

    def plan(self, component_ids: list[str]) -> ResolutionResult:
        """Resolve dependencies without loading anything (dry run)."""
        self._require_open()
        self._require_permission("component:read", operation="plan")
        resolver = DependencyResolver(self.session.registry)
        result = resolver.resolve(
            component_ids,
            permissions=self.permissions,
            context=self._resolution_context(),
            strict=False,
        )
        self.session.journal.write(
            "dependencies.planned",
            self.execution_id,
            requested=component_ids,
            order=result.ids(),
            ok=result.ok,
            missing=result.missing,
            cycles=result.cycles,
        )
        return result

    def _resolution_context(self) -> dict[str, Any]:
        return {
            "task": {
                "intents": self.task.intents,
                "capabilities": self.task.capabilities,
                "categories": self.task.categories,
            },
            "active_ids": sorted(self.active),
            "selected_capabilities": sorted(
                cap for comp in self.active.values() for cap in comp.metadata.get("capabilities", [])
            ),
            "flags": {},
        }

    # -- activation -------------------------------------------------------

    def activate(
        self,
        component_ids: list[str],
        *,
        include_optional_justified_by: dict[str, str] | None = None,
        reason: str = "selected",
    ) -> dict[str, Any]:
        """Activate components atomically: either all load, or none stay active."""
        self._require_open()
        self._require_permission("component:activate", operation="activate")
        if not component_ids:
            raise PersonalSetupError("EMPTY_ACTIVATION", "activation requires at least one component id.")
        started = time.perf_counter()
        registry = self.session.registry
        unique: list[str] = []
        duplicates_in_request = 0
        for cid in component_ids:
            if cid in unique:
                duplicates_in_request += 1
                continue
            unique.append(cid)
        for cid in unique:
            if cid not in registry:
                self._deny(
                    "UNKNOWN_COMPONENT",
                    f"Cannot activate unknown component {cid!r}.",
                    operation="activate",
                    component_id=cid,
                )

        # permissions first: validate every requested component before touching disk
        for cid in unique:
            comp = registry.get(cid)
            try:
                enforce_activation(comp, self.permissions, execution_id=self.execution_id)
            except PermissionDeniedError as exc:
                self._deny(
                    exc.details.get("detail_code", "PERMISSION_DENIED"),
                    str(exc.message),
                    operation="activate",
                    component_id=cid,
                    missing=exc.details.get("missing", []),
                )

        resolver = DependencyResolver(registry)
        try:
            resolution = resolver.resolve(
                unique,
                permissions=self.permissions,
                context=self._resolution_context(),
                include_optional_justified_by=include_optional_justified_by,
                strict=True,
            )
        except PersonalSetupError as exc:
            self.denials.append({"operation": "activate", **exc.to_dict()})
            self.counters["denied_operations"] += 1
            self.session.security_log.write(
                "security.activation_failed",
                self.execution_id,
                code=exc.code,
                details=exc.details,
            )
            self.session.journal.write(
                "activation.failed", self.execution_id, requested=unique, error=exc.to_dict()
            )
            raise

        newly: list[ActiveComponent] = []
        try:
            for node in resolution.order:
                if node.id in self.active:
                    self.counters["components_reused"] += 1
                    self.counters["duplicates_prevented"] += 1
                    continue
                loaded = self.loader.load(node.id, reason=node.kind if node.kind != "requested" else reason)
                active = ActiveComponent(
                    id=node.id,
                    kind=node.kind,
                    loaded_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    load_count=loaded.load_count,
                    bytes_loaded=loaded.bytes_loaded,
                    reason=node.reason,
                    metadata=loaded.metadata,
                )
                self.active[node.id] = active
                newly.append(active)
        except PersonalSetupError:
            for active in newly:
                self.active.pop(active.id, None)
                self.loader.unload(active.id)
            raise

        self.counters["activations"] += 1
        self.counters["components_loaded"] += len(newly)
        # A no-op activation means every requested id was already active; that is a
        # prevented duplicate even if the resolver had no reason to revisit it.
        if not newly and unique and all(cid in self.active for cid in unique):
            already = sum(1 for cid in unique if cid in self.active)
            self.counters["duplicates_prevented"] += already
            resolution.duplicates_prevented += already
        self.counters["duplicates_prevented"] += duplicates_in_request + resolution.duplicates_prevented
        self.counters["dependencies_resolved"] += sum(
            1 for node in resolution.order if node.kind in ("required", "conditional")
        )
        self.counters["optional_loaded"] += sum(1 for node in resolution.order if node.kind == "optional")
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        self.timings["activation_ms"] = elapsed
        for comp in newly:
            self.session.register_receipt(comp.id, self.execution_id)
        summary = {
            "execution_id": self.execution_id,
            "requested": unique,
            "activated": [c.id for c in newly],
            "already_active": [cid for cid in unique if cid in self.active and cid not in {c.id for c in newly}],
            "order": resolution.ids(),
            "kinds": {n.id: n.kind for n in resolution.order},
            "optional_available": resolution.optional_available,
            "conditional_skipped": resolution.conditional_skipped,
            "duplicates_prevented": duplicates_in_request + resolution.duplicates_prevented,
            "elapsed_ms": elapsed,
            "active_total": len(self.active),
        }
        self.session.journal.write("components.activated", self.execution_id, **summary)
        return summary

    def deactivate(self, component_id: str, *, cascade: bool = False) -> dict[str, Any]:
        """Revoke a component.  With cascade=True also revoke its dependents."""
        self._require_open()
        self._require_permission("component:activate", operation="deactivate")
        self._require_active(component_id, operation="deactivate")
        removed = [component_id]
        if cascade:
            changed = True
            while changed:
                changed = False
                for cid, comp in list(self.active.items()):
                    if cid in removed:
                        continue
                    dep_ids = {d["id"] for d in comp.metadata.get("dependencies", [])}
                    if dep_ids & set(removed):
                        removed.append(cid)
                        changed = True
        for cid in removed:
            self.active.pop(cid, None)
        self.session.journal.write(
            "components.deactivated", self.execution_id, removed=removed, cascade=cascade
        )
        return {"removed": removed, "active_total": len(self.active)}

    # -- reading instructions --------------------------------------------

    def read(self, component_id: str, *, section: str | None = None) -> dict[str, Any]:
        """Return the instructions of an **active** component."""
        self._require_open()
        self._require_permission("component:read", operation="read", component_id=component_id)
        self._require_active(component_id, operation="read")
        loaded = self.loader.load(component_id, reason="read")
        body = loaded.content
        if section:
            normalized = {k.lower(): v for k, v in loaded.sections.items()}
            if section.lower() not in normalized:
                self.session.journal.write(
                    "component.section_missing",
                    self.execution_id,
                    component=component_id,
                    requested=section,
                    available=list(loaded.sections),
                )
                raise PersonalSetupError(
                    "SECTION_NOT_FOUND",
                    f"Section {section!r} not found in {component_id}; available: {list(loaded.sections)}",
                    {"component_id": component_id, "section": section},
                )
            body = normalized[section.lower()]
        self.session.journal.write(
            "component.read",
            self.execution_id,
            component=component_id,
            section=section,
            bytes=len(body.encode("utf-8")),
        )
        return {
            "id": component_id,
            "type": loaded.type,
            "name": loaded.name,
            "path": loaded.path,
            "section": section,
            "content": body,
            "bytes": len(body.encode("utf-8")),
        }

    def capabilities(self) -> dict[str, Any]:
        """Capabilities available *now* (active components only)."""
        self._require_open()
        mapping: dict[str, list[str]] = {}
        for active in self.active.values():
            for cap in active.metadata.get("capabilities", []):
                mapping.setdefault(cap, []).append(active.id)
        return {
            "execution_id": self.execution_id,
            "capabilities": {k: sorted(v) for k, v in sorted(mapping.items())},
            "active": sorted(self.active),
        }

    # -- tools ------------------------------------------------------------

    def _tool_manifests(self) -> list[dict[str, Any]]:
        manifests: list[dict[str, Any]] = []
        for active in self.active.values():
            for entry in (active.metadata.get("entrypoints") or {}).get("mcp", []) or []:
                manifests.append(
                    {
                        "name": entry["name"],
                        "description": entry.get("description", ""),
                        "input_schema": entry.get("input_schema", {}),
                        "output_schema": entry.get("output_schema", {}),
                        "component": active.id,
                    }
                )
        return manifests

    def tool_manifest(self) -> dict[str, Any]:
        self._require_open()
        self._require_permission("component:read", operation="tool_manifest")
        return {
            "execution_id": self.execution_id,
            "tools": self._tool_manifests(),
            "permissions": self.permissions.to_dict(),
            "note": "Only active tools are exposed. Invocation requires tools:execute.",
        }

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        self._require_open()
        arguments = arguments or {}
        # Permission first: an unpermitted caller must not learn tool availability
        # (and the failure reason must be the permission, not "not available").
        self._require_open_tool_permission(name)
        manifests = [m for m in self._tool_manifests() if m["name"] == name]
        if not manifests:
            active_tool_components = [
                a.id for a in self.active.values() if a.metadata.get("type") == "tool"
            ]
            self._deny(
                "TOOL_NOT_AVAILABLE",
                f"Tool {name!r} is not available in this execution "
                f"(active tools: {active_tool_components}).",
                operation="call_tool",
                tool=name,
            )
        manifest = manifests[0]
        schema = manifest.get("input_schema") or {}
        errors = validate_arguments(arguments, schema)
        if errors:
            self._deny(
                "TOOL_INVALID_ARGUMENTS",
                f"Arguments for tool {name!r} failed validation: {errors}",
                operation="call_tool",
                tool=name,
                errors=errors,
            )
        component_id = manifest["component"]
        comp = self.session.registry.get(component_id)
        if "tools:execute" not in (comp.get("permissions", {}).get("grants") or []):
            self._deny(
                "TOOL_PERMISSION_UNDECLARED",
                f"Tool {name!r} doesn't declare 'tools:execute'; refusing to invoke.",
                operation="call_tool",
                tool=name,
                component_id=component_id,
            )
        handler = TOOL_HANDLERS.get(name)
        if handler is None:
            self._deny(
                "TOOL_HANDLER_MISSING",
                f"Tool {name!r} is declared but has no verified runtime handler in this build. "
                "Declared tools without handlers are advisory-only (see LIMITATIONS.md).",
                operation="call_tool",
                tool=name,
                component_id=component_id,
            )
        started = time.perf_counter()
        try:
            output = handler(copy.deepcopy(arguments))
        except Exception as exc:  # noqa: BLE001 - surfaced, not swallowed
            self.session.journal.write(
                "tool.failed",
                self.execution_id,
                tool=name,
                component=component_id,
                error=str(exc),
            )
            raise PersonalSetupError(
                "TOOL_EXECUTION_FAILED",
                f"Tool {name!r} raised: {exc}",
                {"tool": name, "component_id": component_id},
            ) from exc
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        invocation = {
            "name": name,
            "component": component_id,
            "arguments": arguments,
            "elapsed_ms": elapsed,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        self.tool_invocations.append(invocation)
        self.session.executed_tool_calls += 1
        self.session.journal.write("tool.called", self.execution_id, **invocation)
        return {
            "execution_id": self.execution_id,
            "tool": name,
            "component": component_id,
            "output": output,
            "elapsed_ms": elapsed,
        }

    def _require_open_tool_permission(self, tool: str) -> None:
        if not self.permissions.holds("tools:execute"):
            self._deny(
                "PERMISSION_NOT_HELD",
                f"Invocating tool {tool!r} requires 'tools:execute', which this execution does not hold.",
                operation="call_tool",
                tool=tool,
                permission="tools:execute",
            )

    # -- dynamic imports (scoped inclusion of instructions) ---------------

    def import_resource(self, component_id: str) -> dict[str, Any]:
        """Import an active component's instructions into the working set explicitly.

        Unlike ``read`` (which returns content on demand), an import marks the
        resource as included for the lifetime of the execution and returns an
        unload token.
        """
        self._require_open()
        self._require_permission("component:read", operation="import", component_id=component_id)
        self._require_active(component_id, operation="import")
        if component_id in self.imports:
            self.counters["duplicates_prevented"] += 1
            existing = self.imports[component_id]
            return {"token": existing["token"], "component_id": component_id, "reused": True}
        loaded = self.loader.load(component_id, reason="import")
        token = f"import.{self.execution_id}.{component_id}.{len(self.imports) + 1}"
        self.imports[component_id] = {
            "token": token,
            "component_id": component_id,
            "bytes": loaded.bytes_loaded,
            "imported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        self.counters["imports"] += 1
        self.session.journal.write(
            "component.imported", self.execution_id, component=component_id, token=token
        )
        return {"token": token, "component_id": component_id, "bytes": loaded.bytes_loaded, "reused": False}

    def unload(self, token: str) -> dict[str, Any]:
        self._require_open()
        self._require_permission("component:activate", operation="unload")
        for cid, item in list(self.imports.items()):
            if item["token"] == token:
                self.imports.pop(cid)
                self.loader.unload(cid)
                self.counters["unloads"] += 1
                self.session.journal.write(
                    "component.unloaded", self.execution_id, component=cid, token=token
                )
                return {"unloaded": cid, "token": token}
        self._deny("UNKNOWN_IMPORT_TOKEN", f"Import token {token!r} is not known.", operation="unload")

    # -- status & audit ---------------------------------------------------

    def list_active(self, detail: str = "brief") -> dict[str, Any]:
        self._require_open()
        items = []
        for active in sorted(self.active.values(), key=lambda a: a.id):
            entry = active.to_dict()
            if detail == "full":
                entry["description"] = active.metadata.get("description", "")
                entry["capabilities"] = active.metadata.get("capabilities", [])
                entry["permissions"] = active.metadata.get("permissions", {})
            items.append(entry)
        return {
            "execution_id": self.execution_id,
            "closed": self.closed,
            "count": len(items),
            "components": items,
            "imports": list(self.imports.values()),
        }

    def status(self) -> dict[str, Any]:
        self._require_open()
        return {
            "execution_id": self.execution_id,
            "task_id": self.task.task_id,
            "permissions_profile": self.permissions_profile,
            "permissions": self.permissions.to_dict(),
            "counters": dict(self.counters),
            "timings": dict(self.timings),
            "journal_records": len(self.session.journal.read(execution_id=self.execution_id)),
            "denials": self.denials,
        }

    def metrics(self) -> dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "components_active": len(self.active),
            "components_loaded": self.counters["components_loaded"],
            "components_ignored": max(
                0, len(self.session.registry) - len(self.active)
            ),
            "dependencies_resolved": self.counters["dependencies_resolved"],
            "duplicates_prevented": self.counters["duplicates_prevented"],
            "denied_operations": self.counters["denied_operations"],
            "files_read": len(self.loader.files_opened()),
            "files_read_list": self.loader.files_opened(),
            "tool_calls": len(self.tool_invocations),
            "discovery_ms": self.timings.get("discovery_ms"),
            "activation_ms": self.timings.get("activation_ms"),
        }

    def close(self, reason: str = "completed") -> dict[str, Any]:
        with self._lock:
            if self.closed:
                return {"execution_id": self.execution_id, "closed": True, "already_closed": True}
            summary = {
                "execution_id": self.execution_id,
                "closed": True,
                "reason": reason,
                "duration_ms": round((time.time() - self.started_at) * 1000, 2),
                "components_activated": sorted(self.active),
                "counters": dict(self.counters),
                "timings": dict(self.timings),
                "denials": len(self.denials),
            }
            self.closed = True
            self.active.clear()
            self.imports.clear()
            self.loader.clear()
            unregister_loader(self.loader)
            self.session.journal.write("execution.closed", self.execution_id, **summary)
            return {**summary, "closed": True}


def validate_arguments(arguments: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    """Validate tool arguments against the tool's declared JSON Schema.

    The declared schema is the root of its own document, so the validator is
    constructed with it (not with the metadata schema) and ``$ref`` paths, if
    any, resolve inside the tool schema.
    """
    from .metadata import SchemaValidator

    if not schema:
        return []
    try:
        validator = SchemaValidator(schema)
        return [e.replace("$", "arguments", 1) for e in validator.validate(arguments, "$")]
    except Exception as exc:  # noqa: BLE001 - a broken schema must fail closed
        return [f"tool schema could not be evaluated: {exc}"]


def register_tool_handler(name: str, handler: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    if not TOOL_NAME_RE.match(name):
        raise ValueError(f"Invalid tool name: {name!r}")
    TOOL_HANDLERS[name] = handler


def start_execution(
    session: PersonalSetupSession,
    task_text: str,
    *,
    explicit: dict[str, Any] | None = None,
    permissions: list[str] | None = None,
    permissions_profile: str = "default",
    analyzer: TaskAnalyzer | None = None,
    notes: str = "",
) -> Execution:
    analyzer = analyzer or HeuristicTaskAnalyzer()
    spec = analyzer.analyze(task_text, explicit)
    # An explicit permission list is authoritative for the execution (principle of
    # least privilege). Without one, the execution inherits the session's set.
    if permissions is not None:
        perms = PermissionSet.from_iterable(permissions)
    else:
        perms = PermissionSet.from_iterable(session.permissions.granted)
    return Execution(
        session,
        spec,
        permissions=perms,
        permissions_profile=permissions_profile,
        analyzer=analyzer,
        notes=notes,
    )
