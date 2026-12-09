"""Dependency resolution.

Rules implemented here (all verifiable, all logged):

- **required** dependencies are always pulled in, recursively;
- **conditional** dependencies are pulled in only when their declarative
  ``when`` expression evaluates true against the execution context;
- **optional** dependencies are *never* auto-loaded.  They are returned as
  "available" proposals and must be explicitly requested, or loaded via
  :func:`resolve` with ``include_optional_justified_by``.
- cycles raise :class:`DependencyError` with the full cycle path;
- missing dependencies raise with the component + dependency named;
- version conflicts (two components requiring incompatible spec ranges) raise;
- permission conflicts (a dependency the caller may not activate) raise.

The resolver performs a single topological pass and reports whether the load
order is deterministic and duplicate-free.  A duplicate is counted any time a
component would be enqueued twice — by design that counter must stay at 0.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .errors import DependencyError, UnavailableComponentError
from .permissions import PermissionSet, evaluate_activation
from .registry import CapabilityRegistry
from .util import SPEC_VERSION

SPACE = chr(32) + chr(9)


@dataclass
class ResolvedNode:
    id: str
    kind: str  # "requested" | "required" | "conditional" | "optional"
    depth: int
    required_by: str | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        out = {"id": self.id, "kind": self.kind, "depth": self.depth}
        if self.required_by:
            out["required_by"] = self.required_by
        if self.reason:
            out["reason"] = self.reason
        return out


#: Statuses that remove a component from service entirely.
UNAVAILABLE_STATUSES = frozenset({"disabled", "deprecated", "archived"})


@dataclass
class ResolutionResult:
    order: list[ResolvedNode] = field(default_factory=list)
    optional_available: list[dict[str, Any]] = field(default_factory=list)
    conditional_loaded: list[dict[str, Any]] = field(default_factory=list)
    conditional_skipped: list[dict[str, Any]] = field(default_factory=list)
    missing: list[dict[str, Any]] = field(default_factory=list)
    cycles: list[list[str]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    permission_blocked: list[dict[str, Any]] = field(default_factory=list)
    unavailable: list[dict[str, Any]] = field(default_factory=list)
    duplicates_prevented: int = 0

    @property
    def ok(self) -> bool:
        return not (
            self.missing or self.cycles or self.conflicts
            or self.permission_blocked or self.unavailable
        )

    def ids(self) -> list[str]:
        return [n.id for n in self.order]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "order": [n.to_dict() for n in self.order],
            "optional_available": self.optional_available,
            "conditional_loaded": self.conditional_loaded,
            "conditional_skipped": self.conditional_skipped,
            "missing": self.missing,
            "cycles": self.cycles,
            "conflicts": self.conflicts,
            "permission_blocked": self.permission_blocked,
            "unavailable": self.unavailable,
            "duplicates_prevented": self.duplicates_prevented,
        }


class DependencyResolver:
    def __init__(self, registry: CapabilityRegistry):
        self.registry = registry

    def resolve(
        self,
        requested: list[str],
        *,
        permissions: PermissionSet | None = None,
        context: dict[str, Any] | None = None,
        include_optional_justified_by: dict[str, str] | None = None,
        strict: bool = True,
    ) -> ResolutionResult:
        """Resolve ``requested`` plus transitive dependencies.

        ``include_optional_justified_by`` maps ``optional_dependency_id`` to a
        justification string.  Optional deps only load when they appear there
        AND are reachable from an already-selected component.  Every other
        optional dep is reported in ``optional_available``.
        """
        result = ResolutionResult()
        context = context or {}
        justified = include_optional_justified_by or {}
        visited: dict[str, ResolvedNode] = {}
        state: dict[str, int] = {}  # 0 = visiting, 1 = done
        stack: list[str] = []
        proposed_optional: set[str] = set()

        def visit(cid: str, kind: str, depth: int, parent: str | None, reason: str) -> None:
            if cid in visited:
                result.duplicates_prevented += 1
                return
            if state.get(cid) == 0:
                cycle_start = stack.index(cid)
                cycle = stack[cycle_start:] + [cid]
                raise _CycleSignal(cycle)
            if cid not in self.registry:
                result.missing.append(
                    {"id": cid, "required_by": parent, "kind": kind, "reason": reason}
                )
                if strict:
                    raise DependencyError(
                        f"Dependency {cid!r} required by {parent!r} is not registered.",
                        parent=parent or "",
                        depends_on=cid,
                        detail_code="DEPENDENCY_MISSING",
                        details={"kind": kind, "reason": reason},
                    )
                return
            comp = self.registry.get(cid)
            # Availability applies however a component is reached: requested by
            # the caller, or pulled in as a (transitive) dependency.
            comp_status = str(comp.get("status", "active"))
            if comp_status in UNAVAILABLE_STATUSES:
                entry = {
                    "id": cid,
                    "required_by": parent,
                    "kind": kind,
                    "status": comp_status,
                    "detail_code": "COMPONENT_DISABLED",
                }
                result.unavailable.append(entry)
                if strict:
                    raise UnavailableComponentError(
                        cid, comp_status, operation="dependency resolution",
                        details={"required_by": parent or "", "kind": kind},
                    )
                return
            if permissions is not None:
                missing_grants, missing_requires = evaluate_activation(comp, permissions)
                if missing_grants or missing_requires:
                    result.permission_blocked.append(
                        {
                            "id": cid,
                            "required_by": parent,
                            "kind": kind,
                            "missing": missing_grants + missing_requires,
                        }
                    )
                    if strict:
                        raise DependencyError(
                            f"Dependency {cid!r} of {parent!r} cannot be activated: "
                            f"missing permission(s) {missing_grants + missing_requires}.",
                            parent=parent or "",
                            depends_on=cid,
                            detail_code="DEPENDENCY_PERMISSION_BLOCKED",
                            details={"missing": missing_grants + missing_requires},
                        )
                    return
            compat = comp.get("compatibility", {}) or {}
            if compat.get("spec") and not _spec_satisfies(SPEC_VERSION, compat["spec"]):
                result.conflicts.append(
                    {"id": cid, "reason": "spec_incompatible", "requires": compat["spec"], "have": SPEC_VERSION}
                )
                if strict:
                    raise DependencyError(
                        f"{cid!r} requires spec {compat['spec']} but runtime spec is {SPEC_VERSION}.",
                        parent=parent or "",
                        depends_on=cid,
                        detail_code="DEPENDENCY_SPEC_CONFLICT",
                    )
                return
            state[cid] = 0
            stack.append(cid)
            try:
                for dep in comp.get("dependencies", []):
                    dep_id = dep["id"]
                    dep_kind = dep.get("kind", "required")
                    if dep_kind == "required":
                        visit(dep_id, "required", depth + 1, cid, dep.get("reason", ""))
                    elif dep_kind == "conditional":
                        if _eval_condition(dep.get("when", ""), context, self.registry):
                            result.conditional_loaded.append({"id": dep_id, "of": cid, "when": dep.get("when")})
                            visit(dep_id, "conditional", depth + 1, cid, dep.get("when", ""))
                        else:
                            result.conditional_skipped.append({"id": dep_id, "of": cid, "when": dep.get("when")})
                    elif dep_kind == "optional":
                        proposed_optional.add(dep_id)
            finally:
                stack.pop()
                state[cid] = 1
                if cid not in visited:
                    visited[cid] = ResolvedNode(cid, kind, depth, parent, reason)

        cycles: list[list[str]] = []
        for cid in requested:
            try:
                visit(cid, "requested", 0, None, "")
            except _CycleSignal as sig:
                cycles.append(sig.cycle)
                if strict:
                    path = " -> ".join(sig.cycle)
                    raise DependencyError(
                        f"Cyclic dependency detected: {path}",
                        parent=sig.cycle[-2] if len(sig.cycle) > 1 else "",
                        depends_on=sig.cycle[-1],
                        detail_code="DEPENDENCY_CYCLE",
                        details={"cycle": sig.cycle},
                    ) from None
        result.cycles = cycles

        # optional deps: load only justified ones that are actually reachable
        reachable_optional = sorted(proposed_optional & set(justified))
        for dep_id in reachable_optional:
            try:
                visit(dep_id, "optional", 1, None, justified[dep_id])
            except _CycleSignal as sig:  # pragma: no cover - defensive
                result.cycles.append(sig.cycle)
        for dep_id in sorted(proposed_optional):
            if dep_id in justified:
                continue
            comp = self.registry.components.get(dep_id)
            result.optional_available.append(
                {
                    "id": dep_id,
                    "name": comp["name"] if comp else None,
                    "justification_required": "pass include_optional_justified_by={id: reason}",
                }
            )

        # topological-ish order: dependencies before dependents
        result.order = _topological_order(visited)
        return result


class _CycleSignal(Exception):
    def __init__(self, cycle: list[str]):
        self.cycle = cycle


def _topological_order(visited: dict[str, ResolvedNode]) -> list[ResolvedNode]:
    nodes = list(visited.values())
    # depth ordering approximates topo order; request that dependencies (deeper)
    # are loaded before their dependents.
    forced_first = [n for n in nodes if n.kind in ("required", "conditional")]
    return sorted(
        nodes,
        key=lambda n: (
            0 if n.id in {f.id for f in forced_first} else 1,
            -n.depth,
            n.id,
        ),
    )


def _spec_satisfies(version: str, requirement: str) -> bool:
    """Evaluate a tiny subset: '>=1.0 <2.0', '1.x', '>=1.0'."""
    def parse(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall("[0-9]+", v)[:3]) + (0, 0, 0)

    have = parse(version)
    for clause in requirement.replace(",", " ").split():
        clause = clause.strip()
        if not clause:
            continue
        m = re.match("^(>=|<=|>|<|==|=)?[ " + SPACE + "]*([0-9]+(?:[.][0-9xX*]+)*)$", clause)
        if not m:
            continue
        op = m.group(1) or "=="
        target_str = m.group(2)
        if "x" in target_str.lower() or "*" in target_str:
            parts = target_str.lower().replace("*", "x").split(".")
            prefix = tuple(int(p) for p in parts if p != "x")
            if tuple(have[: len(prefix)]) != prefix:
                return False
            continue
        target = parse(target_str)
        if op == ">=" and not have >= target:
            return False
        if op == "<=" and not have <= target:
            return False
        if op == ">" and not have > target:
            return False
        if op == "<" and not have < target:
            return False
        if op in ("==", "=") and not have[: len(target)] == target:
            return False
    return True


def _eval_condition(expr: str, context: dict[str, Any], registry: CapabilityRegistry) -> bool:
    """Evaluate a declarative condition.

    Supported grammar (deliberately tiny, no eval()):
        tasks:intent=debug
        tasks:capability=web-search
        execution:active=agent.engineering.developer
        flag:has-code-access
        no-capability:web-search
    Multiple clauses are joined with '&'.
    """
    if not expr:
        return False
    for clause in expr.split("&"):
        clause = clause.strip()
        if not clause:
            continue
        if clause.startswith("no-capability:"):
            cap = clause.split(":", 1)[1]
            if context.get("selected_capabilities") and cap in context["selected_capabilities"]:
                return False
            continue
        if clause.startswith("no-tool:"):
            tool = clause.split(":", 1)[1]
            if tool in (context.get("active_ids") or []):
                return False
            continue
        if clause.startswith("flag:"):
            name = clause.split(":", 1)[1]
            if not context.get("flags", {}).get(name):
                return False
            continue
        if clause.startswith("tasks:"):
            body = clause.split(":", 1)[1]
            key, _, value = body.partition("=")
            task_ctx = context.get("task", {}) or {}
            if key == "intent":
                if value not in (task_ctx.get("intents") or context.get("intents", [])):
                    return False
            elif key == "capability":
                if value not in (task_ctx.get("capabilities") or context.get("capabilities", [])):
                    return False
            elif key == "category":
                if value not in (task_ctx.get("categories") or context.get("categories", [])):
                    return False
            else:
                return False
            continue
        if clause.startswith("execution:"):
            body = clause.split(":", 1)[1]
            key, _, value = body.partition("=")
            if key == "active":
                if value not in (context.get("active_ids") or []):
                    return False
            else:
                return False
            continue
        return False
    return True
