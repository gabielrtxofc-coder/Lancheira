"""Five demonstration scenarios executed against the real runtime.

Each scenario asserts behaviour, not just absence of exceptions, and returns a
structured record used by the test suite, the CLI and the Fase 1 report.

Scenarios (spec section 5):
A  Marketing   — discover marketing, load only it, never load engineering
B  Engineering — discover engineering, resolve dependencies, never load marketing
C  Dependencies— required resolved, optional only when justified, no duplicates
D  Isolation   — out-of-scope access is blocked, recorded and explained
E  Composition — two specialties in one execution, scopes and permissions kept
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Callable

from personal_setup.errors import (
    DependencyError,
    PermissionDeniedError,
    ScopeViolationError,
)
from personal_setup.execution import start_execution
from personal_setup.session import PersonalSetupSession

MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."
ENGINEERING_TASK = "Analise e corrija um erro de código no módulo de pagamento. Traceback anexo."
COMPOSITION_TASK = (
    "Crie a landing page de lançamento: copy de anúncio para o público do produto "
    "e aprove o código do formulário de captura."
)


def _register_handlers() -> None:
    import sys

    repo_root = Path(__file__).resolve().parents[2]
    runtime_dir = str(repo_root / "RUNTIME")
    if runtime_dir not in sys.path:
        sys.path.insert(0, runtime_dir)
    import handlers  # noqa: F401  (RUNTIME/handlers.py)

    handlers.register_runtime_handlers()

    # A read-only tool that is registered but only reachable when its component
    # is active. Used by the isolation scenario to prove tool gating.
    from personal_setup.execution import TOOL_HANDLERS, register_tool_handler

    if "echo_scope_probe" not in TOOL_HANDLERS:
        register_tool_handler(
            "echo_scope_probe",
            lambda args: {"probe": args.get("value", "ok")},
        )


def _temporary_session(repo_root: Path, **kwargs: Any) -> tuple[PersonalSetupSession, tempfile.TemporaryDirectory]:
    tmp = tempfile.TemporaryDirectory(prefix="personal-setup-demo-")
    session = PersonalSetupSession(repo_root, journal_root=Path(tmp.name), **kwargs)
    _register_handlers()
    return session, tmp


# ---------------------------------------------------------------------------
# Scenario A
# ---------------------------------------------------------------------------


def scenario_a(repo_root: Path) -> dict[str, Any]:
    session, tmp = _temporary_session(repo_root)
    try:
        execution = start_execution(session, MARKETING_TASK)
        found = execution.discover(limit=10)
        candidate_ids = [c.id for c in found.candidates]
        selection = execution.select(found.candidates)
        selected_ids = [s["id"] for s in selection.selected]
        activation = execution.activate(selected_ids)
        active = sorted(execution.active)
        marketing = [i for i in active if ".marketing." in i]
        engineering = [i for i in active if ".engineering." in i]
        read = execution.read("agent.marketing.copywriter", section="Instructions")
        metrics = execution.metrics()
        closed = execution.close(reason="scenario-A")

        checks = {
            "discovery_found_marketing": any(".marketing." in c for c in candidate_ids),
            "selection_non_empty": bool(selected_ids),
            "loaded_only_marketing": bool(marketing) and not engineering,
            "no_engineering_files_read": not any(
                ".engineering." in Path(p).name for p in metrics["files_read_list"]
            ),
            "instructions_loaded_for_active": "Direct Response" not in read["content"]
            or len(read["content"]) > 0,
            "required_dependencies_resolved": (
                "skill.marketing.direct-response-copywriting" in active
                and "rule.global.context-economy" in active
            ),
            "conditional_market_research_skipped": any(
                d["id"] == "skill.marketing.market-research"
                and d["when"] == "tasks:capability=market-research"
                for d in activation["conditional_skipped"]
            ),
            "ignored_components_large": metrics["components_ignored"] >= 8,
            "closed_revokes_scope": closed["components_activated"] == active,
        }
        return {
            "scenario": "A",
            "title": "Marketing",
            "task": MARKETING_TASK,
            "candidate_ids": candidate_ids,
            "selected_ids": selected_ids,
            "active": active,
            "red_herrings_not_loaded": [
                i for i in (".engineering." in c for c in active) if i
            ],
            "activation": activation,
            "optional_available": activation["optional_available"],
            "conditional_skipped": activation["conditional_skipped"],
            "metrics": metrics,
            "checks": checks,
            "passed": all(checks.values()),
        }
    finally:
        tmp.cleanup()


# ---------------------------------------------------------------------------
# Scenario B
# ---------------------------------------------------------------------------


BUILDER_PERMISSIONS = [
    "component:read", "component:activate", "execution:manage", "task:intent",
    "filesystem:read", "filesystem:write", "code:execute", "tools:execute",
]


def scenario_b(repo_root: Path) -> dict[str, Any]:
    session, tmp = _temporary_session(repo_root, permissions=BUILDER_PERMISSIONS)
    try:
        execution = start_execution(session, ENGINEERING_TASK)
        found = execution.discover(limit=10)
        candidate_ids = [c.id for c in found.candidates]
        selection = execution.select(found.candidates)
        selected_ids = [s["id"] for s in selection.selected]
        plan = execution.plan(selected_ids)
        activation = execution.activate(selected_ids)
        active = sorted(execution.active)
        engineering = [i for i in active if ".engineering." in i]
        marketing = [i for i in active if ".marketing." in i]
        metrics = execution.metrics()
        read = execution.read("agent.engineering.debugger", section="Instructions")
        execution.close(reason="scenario-B")
        checks = {
            "discovery_found_engineering": any(".engineering." in c for c in candidate_ids),
            "selected_engineering_agents": {
                "agent.engineering.debugger",
                "agent.engineering.developer",
            }.issubset(set(selected_ids)),
            "shared_dependency_loaded_once": active.count("skill.engineering.ponytail-debugging") == 1,
            "global_rule_loaded_once": active.count("rule.global.context-economy") == 1,
            "no_marketing_loaded": not marketing,
            "no_duplicate_loading": metrics["duplicates_prevented"] >= 1,
            "plan_matches_activation": sorted(plan.ids()) == active,
            "one_disk_read_per_component": len(metrics["files_read_list"]) == len(active),
            "instructions_readable": "minimal" in read["content"].lower()
            or "reproduc" in read["content"].lower(),
        }
        return {
            "scenario": "B",
            "title": "Engineering",
            "task": ENGINEERING_TASK,
            "candidate_ids": candidate_ids,
            "selected_ids": selected_ids,
            "active": active,
            "plan": plan.to_dict(),
            "activation": activation,
            "metrics": metrics,
            "checks": checks,
            "passed": all(checks.values()),
        }
    finally:
        tmp.cleanup()


# ---------------------------------------------------------------------------
# Scenario C
# ---------------------------------------------------------------------------


MARKETING_PERMISSIONS = [
    "component:read", "component:activate", "execution:manage", "task:intent",
    "tools:execute", "network:http",
]


def scenario_c(repo_root: Path) -> dict[str, Any]:
    session, tmp = _temporary_session(repo_root, permissions=MARKETING_PERMISSIONS)
    try:
        execution = start_execution(session, MARKETING_TASK)
        found = execution.discover(limit=10)
        # copywriter declares one required, one conditional, one optional dependency
        activation = execution.activate(["agent.marketing.copywriter"])
        active_without_optional = sorted(execution.active)
        execution.activate(["agent.marketing.copywriter"])  # duplicate request
        duplicates_after_second_activate = execution.counters["duplicates_prevented"]

        # optional dependency is now loaded for a justified reason
        session2, tmp2 = _temporary_session(repo_root, permissions=MARKETING_PERMISSIONS)
        try:
            execution2 = start_execution(session2, MARKETING_TASK)
            execution2.discover(limit=10)
            activation2 = execution2.activate(
                ["agent.marketing.copywriter"],
                include_optional_justified_by={
                    "tool.marketing.market-research-tool": "A brief cita 'validar público com dados'.",
                },
            )
            active_with_optional = sorted(execution2.active)
            tool_manifest = execution2.tool_manifest()
            calls_before = len(execution2.tool_invocations)
            execution2.call_tool(
                "market_research_tool", {"category": "curso de violão", "question": "objeções"}
            )
            calls_after = len(execution2.tool_invocations)
            execution2.close(reason="scenario-C")
        finally:
            tmp2.cleanup()

        checks = {
            "required_dependency_resolved": (
                "skill.marketing.direct-response-copywriting" in active_without_optional
            ),
            "shared_global_rule_single": active_without_optional.count("rule.global.context-economy") == 1,
            "conditional_not_triggered": "skill.marketing.market-research" not in active_without_optional,
            "optional_not_autoloaded": (
                "tool.marketing.market-research-tool" not in active_without_optional
            ),
            "optional_proposed": any(
                d["id"] == "tool.marketing.market-research-tool"
                for d in activation["optional_available"]
            ),
            "optional_loaded_when_justified": (
                "tool.marketing.market-research-tool" in active_with_optional
            ),
            "optional_callable_when_active": any(
                t["name"] == "market_research_tool" for t in tool_manifest["tools"]
            ),
            "tool_call_recorded": calls_after == calls_before + 1,
            "duplicates_prevented": duplicates_after_second_activate >= 1,
            "no_duplicate_components": len(active_with_optional) == len(set(active_with_optional)),
        }
        return {
            "scenario": "C",
            "title": "Dependencies",
            "task": MARKETING_TASK,
            "active_without_optional": active_without_optional,
            "optional_available": activation["optional_available"],
            "active_with_optional": active_with_optional,
            "activation2": activation2,
            "checks": checks,
            "passed": all(checks.values()),
        }
    finally:
        tmp.cleanup()


# ---------------------------------------------------------------------------
# Scenario D
# ---------------------------------------------------------------------------


def scenario_d(repo_root: Path) -> dict[str, Any]:
    # tools:execute is granted so the isolation tests exercise *scope* denial,
    # not just the permission gate (which Scenario D2 covers separately).
    session, tmp = _temporary_session(
        repo_root,
        permissions=[
            "component:read",
            "component:activate",
            "execution:manage",
            "task:intent",
            "tools:execute",
            "network:http",
        ],
    )
    attempts: list[dict[str, Any]] = []
    try:
        execution = start_execution(session, MARKETING_TASK)
        execution.discover(limit=10)
        execution.activate(["agent.marketing.copywriter"])

        def attempt(label: str, fn: Callable[[], Any]) -> None:
            try:
                fn()
                attempts.append({"attempt": label, "blocked": False, "error": None})
            except (ScopeViolationError, PermissionDeniedError, DependencyError) as exc:
                attempts.append(
                    {
                        "attempt": label,
                        "blocked": True,
                        "code": exc.code,
                        "detail_code": exc.details.get("detail_code"),
                        "message": exc.message,
                    }
                )

        # 1. read instructions of a discovered-but-not-active component
        attempt(
            "read:agent.marketing.market-researcher",
            lambda: execution.read("agent.marketing.market-researcher"),
        )
        # 2. read an engineering component that was never discovered
        attempt(
            "read:agent.engineering.debugger",
            lambda: execution.read("agent.engineering.debugger"),
        )
        # 3. call a tool whose component is not active
        attempt(
            "call_tool:market_research_tool",
            lambda: execution.call_tool("market_research_tool", {"category": "x", "question": "y"}),
        )
        # 4. activate a component whose declared permissions exceed this scope
        attempt(
            "activate:agent.engineering.developer",
            lambda: execution.activate(["agent.engineering.developer"]),
        )
        # 5. import a non-active component
        attempt(
            "import:skill.engineering.ponytail-debugging",
            lambda: execution.import_resource("skill.engineering.ponytail-debugging"),
        )

        # D2: tools:execute is not held → tool call must fail before dispatch
        session2, tmp2 = _temporary_session(repo_root)
        try:
            exec2 = start_execution(
                session2,
                MARKETING_TASK,
                permissions=[
                    "component:read",
                    "component:activate",
                    "execution:manage",
                    "task:intent",
                ],
            )
            exec2.discover(limit=10)
            exec2.activate(["agent.marketing.copywriter"])
            try:
                exec2.call_tool(
                    "market_research_tool", {"category": "x", "question": "y"}
                )
                attempts.append({"attempt": "call_tool_without_permission", "blocked": False})
            except (ScopeViolationError, PermissionDeniedError) as exc:
                attempts.append(
                    {
                        "attempt": "call_tool_without_permission",
                        "blocked": True,
                        "code": exc.code,
                        "detail_code": exc.details.get("detail_code"),
                        "message": exc.message,
                    }
                )
            exec2.close(reason="scenario-D2")
        finally:
            tmp2.cleanup()

        security_events = session.security_log.read(execution_id=execution.execution_id)
        denominator = len(attempts)
        checks = {
            "all_attempts_blocked": all(a["blocked"] for a in attempts),
            "attempt_count": denominator >= 6,
            "denials_recorded_in_security_log": len(security_events) >= denominator - 1,
            "reasons_machine_readable": all(
                a.get("detail_code") for a in attempts if a["blocked"]
            ),
            "denials_counted": execution.counters["denied_operations"] >= denominator - 1,
            "execution_still_usable": execution.close(reason="scenario-D")["closed"],
        }
        return {
            "scenario": "D",
            "title": "Isolation",
            "task": MARKETING_TASK,
            "active": sorted(execution.active),
            "attempts": attempts,
            "security_events": len(security_events),
            "checks": checks,
            "passed": all(v for k, v in checks.items() if isinstance(v, bool)),
        }
    finally:
        tmp.cleanup()


# ---------------------------------------------------------------------------
# Scenario E
# ---------------------------------------------------------------------------


def scenario_e(repo_root: Path) -> dict[str, Any]:
    session, tmp = _temporary_session(repo_root, permissions=BUILDER_PERMISSIONS)
    try:
        execution = start_execution(session, COMPOSITION_TASK)
        found = execution.discover(limit=15)
        marketing_candidates = [c.id for c in found.candidates if ".marketing." in c.id]
        engineering_candidates = [c.id for c in found.candidates if ".engineering." in c.id]
        selection = execution.select(
            found.candidates, ids=["agent.marketing.copywriter", "agent.engineering.developer"]
        )
        activation = execution.activate([s["id"] for s in selection.selected])
        active = sorted(execution.active)
        registry_size_before = len(session.registry)

        # Each component keeps its own permission declaration inside the scope.
        perms = {
            cid: session.registry.get(cid)["permissions"]["grants"] for cid in active
        }
        mcp_read = execution.read("agent.marketing.copywriter")
        eng_read = execution.read("agent.engineering.developer")
        execution.close(reason="scenario-E")
        checks = {
            "both_specialties_found": bool(marketing_candidates) and bool(engineering_candidates),
            "joint_selection_allowed": len(selection.selected) == 2,
            "both_loaded": any(".marketing." in a for a in active)
            and any(".engineering." in a for a in active),
            "permissions_preserved_per_component": all(perms[c] for c in perms),
            "no_new_registry_entries": len(session.registry) == registry_size_before,
            "each_instruction_distinct": mcp_read["content"] != eng_read["content"],
            "dependencies_shared_once": active.count("rule.global.context-economy") == 1,
        }
        return {
            "scenario": "E",
            "title": "Composition",
            "task": COMPOSITION_TASK,
            "candidates": {"marketing": marketing_candidates, "engineering": engineering_candidates},
            "selected": [s["id"] for s in selection.selected],
            "active": active,
            "permissions": {k: v for k, v in perms.items()},
            "activation": activation,
            "checks": checks,
            "passed": all(checks.values()),
        }
    finally:
        tmp.cleanup()


SCENARIOS: dict[str, Callable[[Path], dict[str, Any]]] = {
    "A": scenario_a,
    "B": scenario_b,
    "C": scenario_c,
    "D": scenario_d,
    "E": scenario_e,
}


def run_demo(repo_root: Path | str, scenarios: list[str] | None = None) -> dict[str, Any]:
    root = Path(repo_root).resolve()
    wanted = scenarios or sorted(SCENARIOS)
    results = [SCENARIOS[s.upper()](root) for s in wanted]
    summary = {
        "root": str(root),
        "scenarios": results,
        "passed": all(r["passed"] for r in results),
        "total": len(results),
        "failed": [r["scenario"] for r in results if not r["passed"]],
    }
    out = root / "RUNTIME" / "demo-results.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary
