"""Shared test fixtures and helpers.

Tests that need broken metadata, dependency cycles or duplicate ids build a
temporary repository instead of modifying the real one.  That keeps the real
repository valid at all times and makes each failure mode explicit.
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

import handlers as runtime_handlers  # noqa: E402

runtime_handlers.register_runtime_handlers()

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
    """A throwaway repository with a CORE symlink and its own components."""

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

    def session(self, **kwargs: Any):
        from personal_setup.session import PersonalSetupSession

        kwargs.setdefault("permissions", DEFAULT_PERMISSIONS)
        kwargs.setdefault("journal_root", self.journal_dir)
        return PersonalSetupSession(self.root, **kwargs)

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def __enter__(self) -> "TempRepo":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.cleanup()


class RealRepoSession:
    """Session against the real repository, with an isolated journal."""

    def __init__(self, **kwargs: Any):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-journal-")
        from personal_setup.session import PersonalSetupSession

        kwargs.setdefault("permissions", DEFAULT_PERMISSIONS)
        kwargs.setdefault("journal_root", Path(self.tmp.name))
        self.session = PersonalSetupSession(REPO_ROOT, **kwargs)

    def __enter__(self):
        return self.session

    def __exit__(self, *exc: Any) -> None:
        self.tmp.cleanup()


def permission_list(*extra: str) -> list[str]:
    return sorted(set(DEFAULT_PERMISSIONS) | set(extra))
