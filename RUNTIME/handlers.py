"""Verified tool handlers for declared Tool components.

Only tools with an entry in this registry can be invoked through the runtime.
A component can *declare* an MCP entrypoint, but unless a handler is registered
here, invocation fails with ``TOOL_HANDLER_MISSING``.  This is intentional: a
declaration is not a capability (see LIMITATIONS.md).

Handlers are pure functions input->output.  They receive a deep copy of the
validated arguments.  They must not read the filesystem or the network unless
the corresponding permission is granted to the execution — the runtime cannot
prevent that in-process, which is why the host must sandbox (ADR-006).
"""

from __future__ import annotations

import ast
import re
from typing import Any

FIXTURE_SOURCE = "fixture://personal-setup-demo"


def market_research_tool(arguments: dict[str, Any]) -> dict[str, Any]:
    """Offline fixture: audience signals for a category."""
    category = str(arguments.get("category", "")).strip()
    question = str(arguments.get("question", "")).strip()
    depth = int(arguments.get("depth", 1) or 1)
    segments = [
        f"{category} — iniciantes que buscam o primeiro resultado",
        f"{category} — praticantes intermediários travados na consistência",
    ]
    objections = [
        "não tenho tempo para acompanhar",
        "já tentei antes e não funcionou",
        "o preço parece alto para o que não conheço",
    ]
    if depth >= 2:
        segments.append(f"{category} — autodidatas que migraram de conteúdo gratuito")
    return {
        "category": category,
        "question": question,
        "depth": max(1, min(depth, 3)),
        "segments": segments,
        "objections": objections,
        "sources": [FIXTURE_SOURCE],
        "disclaimer": "Offline demonstration fixture. Not real market data.",
    }


RULE_CHECKS: dict[str, str] = {
    "bare-except": "warning",
    "mutable-default": "warning",
    "print-debug": "info",
    "todo-marker": "info",
}


def code_analysis_tool(arguments: dict[str, Any]) -> dict[str, Any]:
    """Heuristic, line-based Python analyzer (demonstration, not a linter)."""
    code = str(arguments.get("code", ""))
    strict = bool(arguments.get("strict", False))
    lines = code.splitlines()
    findings: list[dict[str, Any]] = []

    for i, line in enumerate(lines, start=1):
        stripped = line.strip()
        compact = stripped.replace(" ", "").replace("\t", "")
        if compact.startswith("except:") or compact.startswith("except:#"):
            findings.append({"line": i, "rule": "bare-except", "severity": RULE_CHECKS["bare-except"],
                             "message": "Bare except swallows all exceptions."})
        if stripped.startswith("def ") and any(
            marker in compact for marker in ("=[]", "={}", "=()", "=[],", "={},", "=(),")
        ):
            findings.append({"line": i, "rule": "mutable-default", "severity": RULE_CHECKS["mutable-default"],
                             "message": "Mutable default argument is shared between calls."})
        if stripped.startswith("print(") and "# debug" in stripped.lower():
            findings.append({"line": i, "rule": "print-debug", "severity": RULE_CHECKS["print-debug"],
                             "message": "Debug print left in code."})
        if "TODO" in stripped or "FIXME" in stripped:
            findings.append({"line": i, "rule": "todo-marker", "severity": RULE_CHECKS["todo-marker"],
                             "message": "Unresolved marker."})

    syntax_error = None
    try:
        ast.parse(code)
    except SyntaxError as exc:
        syntax_error = {"line": exc.lineno, "message": exc.msg}

    if strict:
        findings = [f for f in findings if f["severity"] != "info"]
    return {
        "lines": len(lines),
        "findings": findings,
        "syntax_error": syntax_error,
        "checker": "heuristic-line-based",
    }


def register_runtime_handlers() -> dict[str, Any]:
    """Idempotently register every verified handler."""
    from personal_setup.execution import register_tool_handler

    handlers = {
        "market_research_tool": market_research_tool,
        "code_analysis_tool": code_analysis_tool,
    }
    for name, fn in handlers.items():
        register_tool_handler(name, fn)
    return {"registered": sorted(handlers)}
