"""Shared test fixtures and helpers.

Tests that need broken metadata, dependency cycles or duplicate ids build a
temporary repository instead of modifying the real one.  That keeps the real
repository valid at all times and makes each failure mode explicit.

Generic mechanism tests (discovery, loading, isolation, composition,
concurrency, security) run against the **fixture catalog** built by
:func:`add_standard_catalog` — component ids in the ``*.test.*`` namespace that
have nothing to do with the official catalog.  Only tests that specifically
validate the official catalog reference real component ids.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "CORE"))
sys.path.insert(0, str(REPO_ROOT / "RUNTIME"))
sys.path.insert(0, str(REPO_ROOT / "TESTS"))

DEFAULT_PERMISSIONS = [
    "component:read",
    "component:activate",
    "execution:manage",
    "task:intent",
    "tools:execute",
    "network:http",
    "filesystem:read",
    "filesystem:write",
    "code:execute",
]


def component_markdown(
    *,
    cid: str,
    ctype: str,
    category: str,
    name: str | None = None,
    description: str = "Test component used by the automated suite.",
    capabilities: Iterable[str] = ("test-capability",),
    tags: Iterable[str] = ("test",),
    keywords: Iterable[str] = (),
    dependencies: list[dict[str, Any]] | None = None,
    grants: Iterable[str] = ("component:read",),
    requires: Iterable[str] = (),
    entrypoints: str = "",
    status: str = "stable",
    extra_metadata: str = "",
    body: str = "## Instructions\n\nTest instructions.\n",
    metadata_fence: str = "personal-setup:metadata",
    spec_version: str = "1.0.0",
) -> str:
    lines: list[str] = [
        f"# {name or cid}",
        "",
        f"```{metadata_fence}",
        f'spec_version: "{spec_version}"',
        f"id: {cid}",
        f"name: {name or cid}",
        f"type: {ctype}",
        f"category: {category}",
        f'description: "{description}"',
        'version: "0.1.0"',
        f"status: {status}",
        "capabilities: [" + ", ".join(capabilities) + "]",
        "tags: [" + ", ".join(tags) + "]",
    ]
    if keywords:
        lines.append("keywords: [" + ", ".join(keywords) + "]")
    if dependencies:
        lines.append("dependencies:")
        for dep in dependencies:
            lines.append(f"  - id: {dep['id']}")
            lines.append(f"    kind: {dep.get('kind', 'required')}")
            if dep.get("when"):
                lines.append(f'    when: "{dep["when"]}"')
            if dep.get("reason"):
                lines.append(f'    reason: "{dep["reason"]}"')
    lines.extend(
        [
            "permissions:",
            "  grants: [" + ", ".join(grants) + "]",
            "  requires: [" + ", ".join(requires) + "]",
        ]
    )
    for extra in (entrypoints, extra_metadata):
        if extra:
            lines.extend(extra.rstrip("\n").split("\n"))
    lines.extend(["```", "", body])
    return "\n".join(lines)


class TempRepo:
    """A throwaway repository with its own components and registry."""

    def __init__(self, prefix: str = "ps-test-"):
        self.dir = Path(tempfile.mkdtemp(prefix=prefix))
        self.root = self.dir / "repo"
        self.root.mkdir()
        # runtime is imported from the real repository; only components and the
        # registry are local to the temporary repo.
        (self.root / "REGISTRY").mkdir()
        (self.root / "RUNTIME").mkdir()
        self.journal_dir = self.dir / "journal"

    def add(self, relative_path: str, content: str) -> Path:
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def add_component(self, **kwargs: Any) -> Path:
        cid = kwargs["cid"]
        ctype = kwargs["ctype"]
        folder = {
            "agent": "AGENTS",
            "skill": "SKILLS",
            "tool": "TOOLS",
            "workflow": "WORKFLOWS",
            "rule": "RULES",
        }[ctype]
        slug = cid.split(".", 2)[-1].replace(".", "-")
        return self.add(f"{folder}/{kwargs['category']}/{slug}.md", component_markdown(**kwargs))

    def runtime(self, **kwargs: Any):
        from personal_setup.runtime import PersonalSetupRuntime

        if "policy" not in kwargs:
            kwargs.setdefault("permissions", DEFAULT_PERMISSIONS)
        kwargs.setdefault("journal_root", self.journal_dir)
        return PersonalSetupRuntime(self.root, **kwargs)

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def __enter__(self) -> "TempRepo":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.cleanup()


class RealRepoRuntime:
    """Runtime against the real repository, with an isolated journal."""

    def __init__(self, **kwargs: Any):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-journal-")
        from personal_setup.runtime import PersonalSetupRuntime

        if "policy" not in kwargs:
            kwargs.setdefault("permissions", DEFAULT_PERMISSIONS)
        kwargs.setdefault("journal_root", Path(self.tmp.name))
        self.runtime = PersonalSetupRuntime(REPO_ROOT, **kwargs)

    def __enter__(self):
        return self.runtime

    def __exit__(self, *exc: Any) -> None:
        self.tmp.cleanup()


def permission_list(*extra: str) -> list[str]:
    return sorted(set(DEFAULT_PERMISSIONS) | set(extra))


# ---------------------------------------------------------------------------
# Standard fixture catalog — independent of the official one
# ---------------------------------------------------------------------------

FIXTURE_WRITER = "agent.test.writer"
FIXTURE_BUILDER = "agent.test.builder"
FIXTURE_SKILL = "skill.test.shared-skill"
FIXTURE_TOOL = "tool.test.echo"
FIXTURE_RULE = "rule.test.standard"
ECHO_TOOL_NAME = "echo_tool"

ECHO_ENTRYPOINTS = """entrypoints:
  tools:
    - name: echo_tool
      description: Echo fixture.
      input_schema:
        type: object
        additionalProperties: false
        required: [value]
        properties:
          value:
            type: string
            maxLength: 64
"""


def add_standard_catalog(repo: "TempRepo") -> None:
    """Two fixture agents sharing a skill, plus a tool and a rule.

    The ids live in the ``*.test.*`` namespace on purpose: generic mechanism
    tests must not depend on the official catalog.
    """
    repo.add_component(
        cid=FIXTURE_SKILL,
        ctype="skill",
        category="test",
        description="Shared fixture skill pulled in by both fixture agents.",
        capabilities=("shared-fixture-capability",),
    )
    repo.add_component(
        cid=FIXTURE_WRITER,
        ctype="agent",
        category="test",
        description="Fixture agent used by the automated suite (writer role).",
        capabilities=("test-capability", "writing-capability"),
        keywords=("escrever", "texto", "fixture"),
        grants=("component:read", "component:activate"),
        dependencies=[
            {"id": FIXTURE_SKILL, "kind": "required", "reason": "shared fixture chain"},
            {"id": FIXTURE_TOOL, "kind": "optional", "reason": "optional fixture tool"},
        ],
    )
    repo.add_component(
        cid=FIXTURE_BUILDER,
        ctype="agent",
        category="test",
        description="Fixture agent used by the automated suite (builder role).",
        capabilities=("test-capability", "building-capability"),
        tags=("test", "fixture", "building"),
        keywords=("construir", "código", "codigo", "fixture"),
        grants=("component:read", "component:activate", "filesystem:write"),
        dependencies=[{"id": FIXTURE_SKILL, "kind": "required", "reason": "shared fixture chain"}],
    )
    repo.add_component(
        cid=FIXTURE_TOOL,
        ctype="tool",
        category="test",
        description="Fixture tool with a verified echo handler.",
        capabilities=("echo-capability",),
        grants=("component:read", "tools:execute"),
        entrypoints=ECHO_ENTRYPOINTS,
    )
    repo.add_component(
        cid=FIXTURE_RULE,
        ctype="rule",
        category="test",
        description="Fixture rule used by the automated suite.",
        capabilities=("rule-capability",),
        tags=("test", "fixture"),
    )


def register_echo_handler() -> None:
    """Register (idempotently) the verified handler for the fixture tool."""
    from personal_setup.execution import register_tool_handler

    def echo_tool(arguments: dict[str, Any]) -> dict[str, Any]:
        return {"echo": arguments.get("value", "")}

    register_tool_handler(ECHO_TOOL_NAME, echo_tool)
