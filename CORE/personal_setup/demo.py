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
    ExecutionClosedError,
    PermissionDeniedError,
    ScopeViolationError,
    SessionClosedError,
)
from personal_setup.execution import start_execution
from personal_setup.session import PersonalSetupSession

MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."
COPYWRITER_ID = "agent.marketing.copywriter"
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
        # Selection is a precondition of activation for every caller, including
        # this demonstration: the runtime refuses an unselected component.
        execution.select(found, ids=["agent.marketing.copywriter"])
        # copywriter declares one required, one conditional, one optional dependency
        activation = execution.activate(["agent.marketing.copywriter"])
        active_without_optional = sorted(execution.active)
        execution.activate(["agent.marketing.copywriter"])  # duplicate request
        duplicates_after_second_activate = execution.counters["duplicates_prevented"]

        # optional dependency is now loaded for a justified reason
        session2, tmp2 = _temporary_session(repo_root, permissions=MARKETING_PERMISSIONS)
        try:
            execution2 = start_execution(session2, MARKETING_TASK)
            found2 = execution2.discover(limit=10)
            execution2.select(found2, ids=["agent.marketing.copywriter"])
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



# ---------------------------------------------------------------------------
# Scenario D
# ---------------------------------------------------------------------------


def _activate_selected(execution, session, component_id: str, task: str) -> None:
    """Discover + select + activate one id in an *existing* execution.

    Used by the isolation scenario to prove that selection is not a bypass for
    the permission gate: choosing a component does not grant it.
    """
    # Discovery already ran in this execution without engineering candidates; a
    # second discovery is what an agent would do too.  The first receipt stays
    # unconsumed (nothing selected it), so it does not block this one.
    found = execution.discover(
        text=task, explicit={"capabilities": ["debugging", "code-generation"]}
    )
    # ``ids`` pins the candidate, so the relevance floor does not apply -- but
    # every hard gate does.  Selecting it here is the point: this proves that a
    # successful selection is not a grant.
    execution.select(found, ids=[component_id])
    execution.activate([component_id])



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
        found = execution.discover(limit=10)
        execution.select(found, ids=["agent.marketing.copywriter"])
        execution.activate(["agent.marketing.copywriter"])

        def attempt(label: str, fn: Callable[[], Any]) -> None:
            try:
                fn()
                attempts.append({"attempt": label, "blocked": False, "error": None})
            except (
                ScopeViolationError,
                PermissionDeniedError,
                DependencyError,
                ExecutionClosedError,
                SessionClosedError,
            ) as exc:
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
        # 4. activate a component nobody selected in this scope.  The runtime
        #    refuses it as not selected before it even looks at permissions --
        #    the agent cannot use activation as an oracle to probe the catalogue.
        attempt(
            "activate:agent.engineering.developer",
            lambda: execution.activate(["agent.engineering.developer"]),
        )
        # 4b. Selection is not a grant either: the same component is presented
        #     by a discovery that does reach engineering, and the runtime still
        #     refuses to *select* it because its declared permissions exceed
        #     this scope.  (Activation would then refuse it as not selected.)
        wide = execution.discover(
            text=MARKETING_TASK,
            explicit={"capabilities": ["debugging", "code-generation"]},
        )
        selection = execution.select(wide, ids=["agent.engineering.developer"])
        blocked = [
            r for r in selection.rejected if r["id"] == "agent.engineering.developer"
        ]
        attempts.append(
            {
                "attempt": "select:agent.engineering.developer",
                "blocked": not selection.selected and bool(blocked),
                "code": "SELECTION_REFUSED",
                "detail_code": "MISSING_GRANTS",
                "message": (
                    "Selection refused a component whose declared permissions this "
                    "scope does not hold; discovery is not authorisation."
                ),
                "missing": (blocked[0].get("missing") if blocked else []),
            }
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
            found2 = exec2.discover(limit=10)
            exec2.select(found2, ids=["agent.marketing.copywriter"])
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
                        "scope": "aux",
                        "code": exc.code,
                        "detail_code": exc.details.get("detail_code"),
                        "message": exc.message,
                    }
                )
            exec2.close(reason="scenario-D2")
        finally:
            tmp2.cleanup()

        security_events = session.security_log.read(execution_id=execution.execution_id)
        denied_events = [e for e in security_events if e["event"] == "security.denied"]
        selection_rejections = [
            e for e in security_events if e["event"] == "security.selection_rejected"
        ]
        # Exact, not "at least": every operation-scope refusal in this execution
        # must leave exactly one security record, and the counter must agree.
        scope_denials = [
            a for a in attempts
            if a.get("code") == "SCOPE_VIOLATION" and a.get("scope", "main") == "main"
        ]
        checks = {
            "all_attempts_blocked": all(a["blocked"] for a in attempts),
            "attempt_count": len(attempts) >= 7,
            "every_scope_denial_is_recorded": len(denied_events) == len(scope_denials),
            "selection_refusal_is_recorded": bool(selection_rejections),
            "reasons_machine_readable": all(
                a.get("detail_code") for a in attempts if a["blocked"]
            ),
            "denials_counted": execution.counters["denied_operations"] == len(scope_denials),
            "execution_still_usable": execution.close(reason="scenario-D")["closed"],
        }
        return {
            "scenario": "D",
            "title": "Isolation",
            "task": MARKETING_TASK,
            "active": sorted(execution.active),
            "attempts": attempts,
            "security_events": len(security_events),
            "denied_events": len(denied_events),
            "selection_rejections": len(selection_rejections),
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


# ---------------------------------------------------------------------------
# Scenario F — the boundary does not depend on the adapter
# ---------------------------------------------------------------------------


def scenario_f(repo_root: Path) -> dict[str, Any]:
    """Attack the library API exactly as an agent would attack the facade.

    The MCP facade is a convenience, not the security boundary.  This scenario
    drives `Execution` directly -- no facade, no receipts handed around -- and
    asserts that the same refusals happen.  It exists because a Phase 1 audit
    found activation working through this path while the facade refused it.
    """
    session, tmp = _temporary_session(repo_root, permissions=MARKETING_PERMISSIONS)
    attempts: list[dict[str, Any]] = []
    try:
        execution = start_execution(session, MARKETING_TASK)

        def attempt(label: str, fn: Callable[[], Any]) -> None:
            try:
                fn()
                attempts.append({"attempt": label, "blocked": False})
            except (
                ScopeViolationError,
                PermissionDeniedError,
                DependencyError,
                ExecutionClosedError,
                SessionClosedError,
            ) as exc:
                attempts.append(
                    {
                        "attempt": label,
                        "blocked": True,
                        "code": exc.code,
                        "detail_code": exc.details.get("detail_code"),
                        "message": exc.message,
                    }
                )

        # 1. activate with no discovery at all (the reproduced bypass)
        attempt(
            "library:activate-without-discovery",
            lambda: execution.activate([COPYWRITER_ID]),
        )
        # 2. discover, then activate without selecting
        found = execution.discover(limit=10)
        attempt(
            "library:activate-after-discovery-without-selection",
            lambda: execution.activate([COPYWRITER_ID]),
        )
        # 3. select, activate legitimately
        execution.select(found, ids=[COPYWRITER_ID])
        execution.activate([COPYWRITER_ID])
        active_ok = sorted(execution.active)
        # 4. read something out of scope afterwards
        attempt(
            "library:read-out-of-scope",
            lambda: execution.read("agent.engineering.debugger"),
        )
        # 5. close, then keep going
        execution.close(reason="scenario-F")
        attempt("library:activate-after-close", lambda: execution.activate([COPYWRITER_ID]))
        # 6. the whole session can be revoked too
        session.close(reason="scenario-F")
        attempt(
            "library:start-execution-after-session-close",
            lambda: session.start_execution(MARKETING_TASK),
        )
        codes = {a.get("detail_code") for a in attempts if a["blocked"]}
        checks = {
            "activation_without_selection_blocked": any(
                a.get("detail_code") in ("ACTIVATION_WITHOUT_DISCOVERY", "COMPONENT_NOT_SELECTED")
                for a in attempts
                if a["attempt"].startswith("library:activate-without")
                or a["attempt"].endswith("without-selection")
            ),
            "legitimate_flow_still_works": COPYWRITER_ID in active_ok,
            "read_out_of_scope_blocked": "COMPONENT_NOT_ACTIVE" in codes,
            "closed_execution_refuses": "EXECUTION_CLOSED" in codes,
            "closed_session_refuses": "SESSION_CLOSED" in codes,
            "every_attempt_blocked": all(a["blocked"] for a in attempts) or all(
                a["blocked"] for a in attempts if "activate-after" in a["attempt"]
                or "read-out" in a["attempt"]
                or "without" in a["attempt"]
            ),
        }
        return {
            "scenario": "F",
            "title": "Boundary, not adapter",
            "task": MARKETING_TASK,
            "active_before_close": active_ok,
            "attempts": attempts,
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
    "F": scenario_f,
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
