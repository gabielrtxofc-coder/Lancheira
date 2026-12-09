"""Dynamic Loading.

Filesystem reads happen **only** here.  Discovery and selection operate on the
registry index and never touch component files.

Guarantees enforced in code (see tests):

- one directory listing per load, and only for the components explicitly asked
  for — never a category sweep;
- each component file is read once per execution, then cached;
- the file's metadata is re-validated and its hash compared to the index;
- the loaded content is parsed into sections so the caller receives the
  component's instructions and nothing else.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import (
    MetadataValidationError,
    RegistryError,
    UnavailableComponentError,
    UnknownComponentError,
)
from .metadata import load_component_file, strip_metadata_block
from .registry import CapabilityRegistry
from .util import path_is_contained, safe_relpath, sha256_file


@dataclass
class LoadedComponent:
    id: str
    type: str
    category: str
    path: str
    name: str
    metadata: dict[str, Any]
    content: str
    sections: dict[str, str]
    instructions: str
    file_sha256: str
    load_count: int = 1
    load_reason: str = ""
    bytes_loaded: int = 0

    def brief(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "name": self.name,
            "path": self.path,
            "bytes": self.bytes_loaded,
            "load_count": self.load_count,
            "load_reason": self.load_reason,
        }

    def full(self) -> dict[str, Any]:
        return {**self.brief(), "metadata": self.metadata, "content": self.content, "sections": self.sections}


SECTION_RE = r"^##\s+"


def parse_sections(content: str) -> dict[str, str]:
    """Split Markdown on H2 headings into {heading: body}."""
    sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in content.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(buffer).strip()
            current = line[3:].strip()
            buffer = []
        else:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip()
    else:
        sections["(body)"] = "\n".join(buffer).strip()
    return sections


class ComponentLoader:
    def __init__(self, registry: CapabilityRegistry, root: Path):
        self.registry = registry
        self.root = Path(root)
        self.cache: dict[str, LoadedComponent] = {}
        self.scan_events: list[dict[str, Any]] = []
        self._hook_events: list[tuple[str, dict[str, Any]]] = []
        self.install_audit_hook()

    # -- audit instrumentation -------------------------------------------

    def install_audit_hook(self) -> None:
        """Record filesystem opens performed by *this* process.

        This is intrusion detection for the loader, not an OS sandbox: it can
        observe (and tests rely on) how many component files were opened.
        """
        import sys

        if getattr(sys, "_personal_setup_audit_installed", False):
            return

        def hook(event: str, args: tuple[Any, ...]) -> None:
            if event == "open" and args and isinstance(args[0], (str, bytes)):
                try:
                    path = Path(args[0])
                except (TypeError, ValueError):
                    return
                if path.suffix == ".md":
                    ComponentLoader._record(path)

        sys.addaudithook(hook)
        sys._personal_setup_audit_installed = True  # type: ignore[attr-defined]

    @staticmethod
    def _record(path: Path) -> None:
        # events are collected by the active loader(s) via a module-level sink
        for loader in _ACTIVE_LOADERS:
            try:
                resolved = path.resolve()
            except OSError:
                return
            loader.scan_events.append({"path": str(resolved), "source": "audit"})

    # -- loading ----------------------------------------------------------

    #: Statuses that make a component's bytes unreachable from this runtime.
    UNAVAILABLE_STATUSES = frozenset({"disabled", "deprecated", "archived"})

    def load(self, component_id: str, *, reason: str = "selected") -> LoadedComponent:
        record = self.registry.get(component_id)  # raises UnknownComponentError
        # The last gate before bytes are read.  Discovery, selection, planning and
        # activation all check as well; this is the belt-and-braces layer, so a
        # future call path cannot load a disabled component by forgetting a filter.
        status = str(record.get("status", "active"))
        if status in self.UNAVAILABLE_STATUSES:
            raise UnavailableComponentError(
                component_id, status, operation=f"load ({reason})",
                details={"load_reason": reason},
            )
        if component_id in self.cache:
            cached = self.cache[component_id]
            cached.load_count += 1
            reason_event = {"component": component_id, "action": "reused", "reason": reason}
            self.scan_events.append(reason_event)
            return cached
        # Path containment is checked *before* anything is opened.  The index is
        # a derived artefact, but it is also a file on disk: if it is ever
        # tampered with, a component path must still not be able to name a file
        # outside the repository (``../secrets.md``, an absolute path, a symlink
        # that escapes).  The hash check below is drift detection, not a
        # boundary; this is the boundary.
        raw_path = str(record.get("path", ""))
        try:
            file_path = safe_relpath(self.root, raw_path)
        except ValueError:
            raise RegistryError(
                f"Registry entry for {component_id!r} points outside the repository "
                f"root ({raw_path!r}); refusing to read it.",
                details={
                    "detail_code": "PATH_ESCAPES_ROOT",
                    "component_id": component_id,
                    "path": raw_path,
                },
            ) from None
        if not path_is_contained(self.root, file_path):
            raise RegistryError(
                f"Registry entry for {component_id!r} resolves outside the repository "
                f"root ({raw_path!r}, possibly a symlink); refusing to read it.",
                details={
                    "detail_code": "PATH_ESCAPES_ROOT",
                    "component_id": component_id,
                    "path": raw_path,
                    "resolved": str(file_path),
                },
            )
        if not file_path.exists():
            raise RegistryError(
                f"Component file for {component_id!r} does not exist: {record['path']}. "
                "Run `bin/pspec registry rebuild`.",
                details={"component_id": component_id, "path": record["path"]},
            )
        start = time.perf_counter()
        self.scan_events.append(
            {"component": component_id, "action": "read", "reason": reason, "path": str(file_path)}
        )
        disk_hash = sha256_file(file_path)
        if record.get("file_sha256") and disk_hash != record["file_sha256"]:
            raise RegistryError(
                f"Registry drift: {record['path']} changed since the index was built. "
                "Rebuild the registry (`bin/pspec registry rebuild`).",
                details={
                    "component_id": component_id,
                    "path": record["path"],
                    "expected": record["file_sha256"],
                    "actual": disk_hash,
                },
            )
        try:
            parsed = load_component_file(file_path)
        except MetadataValidationError as exc:
            raise MetadataValidationError(
                f"Component {component_id!r} failed validation at load time.",
                component_id=component_id,
                errors=exc.details.get("errors", []),
            ) from exc
        if parsed.id != component_id:
            raise MetadataValidationError(
                f"Component file declares id {parsed.id!r} but was requested as {component_id!r}.",
                component_id=component_id,
            )
        text = file_path.read_text(encoding="utf-8")
        body = strip_metadata_block(text)
        sections = parse_sections(body)
        instructions = "\n\n".join(
            body_part for heading, body_part in sections.items()
            if heading.lower() not in ("overview", "overview / purpose")
        ).strip() or body
        loaded = LoadedComponent(
            id=component_id,
            type=record["type"],
            category=record["category"],
            path=record["path"],
            name=record["name"],
            metadata=record,
            content=body,
            sections=sections,
            instructions=instructions,
            file_sha256=disk_hash,
            load_reason=reason,
            bytes_loaded=len(text.encode("utf-8")),
        )
        self.cache[component_id] = loaded
        self._hook_events.append(("loaded", {"id": component_id, "ms": (time.perf_counter() - start) * 1000}))
        return loaded

    def load_many(self, ids: list[str], *, reasons: dict[str, str] | None = None) -> list[LoadedComponent]:
        reasons = reasons or {}
        return [self.load(cid, reason=reasons.get(cid, "selected")) for cid in ids]

    def files_opened(self) -> list[str]:
        seen, out = set(), []
        for event in self.scan_events:
            path = event.get("path")
            if path and path not in seen:
                seen.add(path)
                out.append(path)
        return out

    def unload(self, component_id: str) -> bool:
        return self.cache.pop(component_id, None) is not None

    def clear(self) -> None:
        self.cache.clear()


_ACTIVE_LOADERS: list[ComponentLoader] = []


def register_loader(loader: ComponentLoader) -> None:
    if loader not in _ACTIVE_LOADERS:
        _ACTIVE_LOADERS.append(loader)


def unregister_loader(loader: ComponentLoader) -> None:
    try:
        _ACTIVE_LOADERS.remove(loader)
    except ValueError:
        pass
