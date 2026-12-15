"""Capability Registry: catalogue of metadata for all components.

The registry stores **metadata only**.  Instructions live in the component
files and are never loaded by discovery.

Design notes
------------
- Source of truth: the metadata blocks inside component files.
- Derived artefact: ``REGISTRY/index.json`` (committed, regenerable, additive).
- The index carries a fingerprint of every file so the runtime can detect drift
  (a component edited without rebuilding the index) and fail closed.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import DuplicateIdError, RegistryError, UnknownComponentError
from .metadata import (
    COMPONENT_TYPES,
    METADATA_FENCE,
    load_component_file,
    metadata_hash,
)
from .util import (
    RUNTIME_VERSION,
    SPEC_VERSION,
    dumps_canonical,
    registry_file,
    sha256_bytes,
    sha256_file,
    utc_now_iso,
)

REGISTRY_FORMAT = 1
SKIP_DIRS = {
    ".git",
    ".github",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    "RUNTIME",
    "DOCUMENTATION",
    "TESTS",
    "bin",
    ".arena",
}


@dataclass
class RegistryIssue:
    severity: str  # "error" | "warning"
    code: str
    message: str
    path: str = ""
    component_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        out = {"severity": self.severity, "code": self.code, "message": self.message}
        if self.path:
            out["path"] = self.path
        if self.component_id:
            out["component_id"] = self.component_id
        return out


@dataclass
class FilterSpec:
    """Query parameters for registry search.  All fields are AND-ed."""

    type: str | None = None
    types: list[str] | None = None
    category: str | None = None
    categories: list[str] | None = None
    tags: list[str] | None = None
    tag_mode: str = "any"  # "any" | "all"
    capability: str | None = None
    capabilities: list[str] | None = None
    status: str | None = None
    ids: list[str] | None = None
    text: str | None = None

    def describe(self) -> dict[str, Any]:
        return {
            k: v
            for k, v in {
                "type": self.type,
                "types": self.types,
                "category": self.category,
                "categories": self.categories,
                "tags": self.tags,
                "tag_mode": self.tag_mode if self.tags else None,
                "capability": self.capability,
                "capabilities": self.capabilities,
                "status": self.status,
                "ids": self.ids,
                "text": self.text,
            }.items()
            if v is not None
        }


class CapabilityRegistry:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.components: dict[str, dict[str, Any]] = {}
        self.integrity: dict[str, Any] = {}
        self.stats: dict[str, Any] = {}
        self.meta: dict[str, Any] = {}
        self._file_hashes: dict[str, str] = {}
        self._dirty = True

    # -- building ---------------------------------------------------------

    @classmethod
    def load(cls, root: Path, *, verbose: bool = False) -> "CapabilityRegistry":
        reg = cls(root)
        index_path = registry_file(reg.root)
        if not index_path.exists():
            reg.rebuild(verbose=verbose)
            return reg
        data = json.loads(index_path.read_text(encoding="utf-8"))
        if data.get("registry_format") != REGISTRY_FORMAT:
            raise RegistryError(
                f"Unsupported registry format {data.get('registry_format')!r}; rebuild the index."
            )
        reg._apply_index(data)
        reg._dirty = False
        return reg

    @classmethod
    def build(cls, root: Path, *, verbose: bool = False) -> "CapabilityRegistry":
        reg = cls(root)
        reg.rebuild(verbose=verbose)
        return reg

    def _apply_index(self, data: dict[str, Any]) -> None:
        self.components = {c["id"]: c for c in data.get("components", [])}
        self.integrity = data.get("integrity", {})
        self.stats = data.get("stats", {})
        self.meta = {
            "format": data.get("registry_format"),
            "spec_version": data.get("spec_version"),
            "generated_at": data.get("generated_at"),
            "runtime_version": data.get("runtime_version"),
        }
        self._file_hashes = {c["path"]: c.get("file_sha256", "") for c in self.components.values()}

    # -- scanning ---------------------------------------------------------

    def scan(self, *, verbose: bool = False) -> tuple[list[dict[str, Any]], list[RegistryIssue]]:
        """Walk the repository for component files and validate them."""
        issues: list[RegistryIssue] = []
        found: list[tuple[Path, dict[str, Any]]] = []
        for path in self._candidate_files():
            try:
                rel = path.relative_to(self.root).as_posix()
            except ValueError:
                continue
            try:
                meta = load_component_file(path)
            except Exception as exc:  # noqa: BLE001 - reported as registry issue
                issues.append(
                    RegistryIssue("error", getattr(exc, "code", "PARSE_ERROR"), str(exc), rel)
                )
                continue
            record = dict(meta.data)
            record["path"] = rel
            record["metadata_hash"] = metadata_hash(meta.data)
            record["file_sha256"] = sha256_file(path)
            record["source"] = "repository"
            found.append((path, record))
            for w in meta.warnings:
                issues.append(RegistryIssue("warning", "METADATA_WARNING", w, rel, record["id"]))
            expected_dir = _expected_dir(record["type"])
            if not rel.startswith(expected_dir + "/"):
                issues.append(
                    RegistryIssue(
                        "warning",
                        "UNEXPECTED_LOCATION",
                        f"{record['id']} lives in {rel}; convention is {expected_dir}/",
                        rel,
                        record["id"],
                    )
                )
        components = self._detect_duplicates(found, issues)
        # missing files and broken relationships are checked after the id set is known
        ids = {c["id"] for c in components}
        for comp in components:
            for dep in comp.get("dependencies", []):
                if dep["id"] != "any" and dep["id"] not in ids and not dep["id"].startswith("any."):
                    issues.append(
                        RegistryIssue(
                            "error",
                            "MISSING_DEPENDENCY",
                            f"{comp['id']} depends on {dep['id']} which is not registered",
                            comp["path"],
                            comp["id"],
                        )
                    )
            for field_name in ("skills", "agents", "workflows", "tools", "rules"):
                for ref in comp.get(field_name, []) or []:
                    if ref not in ids:
                        issues.append(
                            RegistryIssue(
                                "warning",
                                "DANGLING_RELATION",
                                f"{comp['id']} references {ref} in {field_name}, not registered",
                                comp["path"],
                                comp["id"],
                            )
                        )
        if verbose:
            print(f"Scanned {len(components)} components, {len(issues)} issue(s).")
        return components, issues

    def _candidate_files(self) -> Iterable[Path]:
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(filenames):
                if not name.endswith(".md"):
                    continue
                path = Path(dirpath) / name
                try:
                    with path.open("r", encoding="utf-8") as fh:
                        for _ in range(20):
                            line = fh.readline()
                            if not line:
                                break
                            if "```" + METADATA_FENCE in line:
                                yield path
                                break
                except (OSError, UnicodeDecodeError):
                    continue

    def _detect_duplicates(
        self, found: list[tuple[Path, dict[str, Any]]], issues: list[RegistryIssue]
    ) -> list[dict[str, Any]]:
        by_id: dict[str, list[dict[str, Any]]] = {}
        for _, record in found:
            by_id.setdefault(record["id"], []).append(record)
        unique: list[dict[str, Any]] = []
        for cid, records in sorted(by_id.items()):
            if len(records) > 1:
                locations = sorted(r["path"] for r in records)
                issues.append(
                    RegistryIssue(
                        "error",
                        "DUPLICATE_ID",
                        f"Component id {cid!r} declared in {len(records)} files: {locations}",
                        locations[0],
                        cid,
                    )
                )
                continue
            unique.append(records[0])
        unique.sort(key=lambda c: (c["type"], c["id"]))
        return unique

    # -- index lifecycle --------------------------------------------------

    def rebuild(self, *, verbose: bool = False) -> dict[str, Any]:
        components, issues = self.scan(verbose=verbose)
        by_type: dict[str, int] = {t: 0 for t in COMPONENT_TYPES}
        by_category: dict[str, int] = {}
        for c in components:
            by_type[c["type"]] = by_type.get(c["type"], 0) + 1
            by_category[c["category"]] = by_category.get(c["category"], 0) + 1
        errors = [i for i in issues if i.severity == "error"]
        warnings = [i for i in issues if i.severity == "warning"]
        data = {
            "registry_format": REGISTRY_FORMAT,
            "spec_version": SPEC_VERSION,
            "runtime_version": RUNTIME_VERSION,
            "generated_at": utc_now_iso(),
            "components": components,
            "stats": {
                "total": len(components),
                "by_type": by_type,
                "by_category": dict(sorted(by_category.items())),
                "files_scanned": len(list(self._candidate_files())),
            },
            "integrity": {
                "ok": not errors,
                "errors": [i.to_dict() for i in errors],
                "warnings": [i.to_dict() for i in warnings],
                "duplicates": [i.message for i in errors if i.code == "DUPLICATE_ID"],
                "fingerprint": self._fingerprint(components),
            },
        }
        self._apply_index(data)
        self._dirty = True
        self._write(data)
        return data

    def validate(self) -> dict[str, Any]:
        """Re-scan the filesystem and compare against the loaded index."""
        components, issues = self.scan()
        errors = [i for i in issues if i.severity == "error"]
        warnings = [i for i in issues if i.severity == "warning"]
        indexed = set(self.components)
        actual = {c["id"] for c in components}
        drift = []
        for cid in sorted(actual - indexed):
            drift.append(f"NEW_COMPONENT_NOT_INDEXED: {cid}")
        for cid in sorted(indexed - actual):
            drift.append(f"STALE_INDEX_ENTRY: {cid}")
        for c in components:
            current = self.components.get(c["id"])
            if current and current.get("file_sha256") != c["file_sha256"]:
                drift.append(f"MODIFIED_FILE: {c['id']} ({c['path']})")
        ok = not errors and not drift
        return {
            "ok": ok,
            "errors": [i.to_dict() for i in errors],
            "warnings": [i.to_dict() for i in warnings],
            "drift": drift,
            "indexed": len(indexed),
            "filesystem": len(actual),
            "fingerprint": self._fingerprint(components),
        }

    def is_current(self) -> bool:
        return self.validate()["ok"]

    def _fingerprint(self, components: list[dict[str, Any]]) -> str:
        payload = [
            {"id": c["id"], "path": c["path"], "file_sha256": c["file_sha256"]}
            for c in sorted(components, key=lambda c: c["id"])
        ]
        return sha256_bytes(dumps_canonical(payload).encode("utf-8"))

    def _write(self, data: dict[str, Any]) -> None:
        path = registry_file(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=False, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)
        self.index_sha256 = sha256_file(path)

    # -- queries ----------------------------------------------------------

    def get(self, component_id: str) -> dict[str, Any]:
        try:
            return self.components[component_id]
        except KeyError:
            raise UnknownComponentError(component_id) from None

    def __contains__(self, component_id: str) -> bool:
        return component_id in self.components

    def __len__(self) -> int:
        return len(self.components)

    def ids(self) -> list[str]:
        return sorted(self.components)

    def all(self) -> list[dict[str, Any]]:
        return [self.components[cid] for cid in self.ids()]

    def search(self, spec: FilterSpec) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for comp in self.all():
            if spec.type and comp["type"] != spec.type:
                continue
            if spec.types and comp["type"] not in spec.types:
                continue
            if spec.category and comp["category"] != spec.category:
                continue
            if spec.categories and comp["category"] not in spec.categories:
                continue
            if spec.status and comp.get("status", "stable") != spec.status:
                continue
            if spec.ids and comp["id"] not in spec.ids:
                continue
            if spec.tags:
                tags = set(comp.get("tags", []))
                if spec.tag_mode == "all":
                    if not set(spec.tags) <= tags:
                        continue
                elif not set(spec.tags) & tags:
                    continue
            if spec.capability and spec.capability not in comp.get("capabilities", []):
                continue
            if spec.capabilities:
                if not set(spec.capabilities) <= set(comp.get("capabilities", [])):
                    continue
            if spec.text and not _text_match(comp, spec.text):
                continue
            results.append(comp)
        return results

    def by_category(self, category: str) -> list[dict[str, Any]]:
        return self.search(FilterSpec(category=category))

    def by_capability(self, capability: str) -> list[dict[str, Any]]:
        return self.search(FilterSpec(capability=capability))

    def by_type(self, component_type: str) -> list[dict[str, Any]]:
        return self.search(FilterSpec(type=component_type))

    # -- mutation ---------------------------------------------------------

    def add_component(self, metadata: dict[str, Any], *, path: str) -> dict[str, Any]:
        """Attach an ephemeral component (used for user-authored compositions)."""
        cid = metadata["id"]
        if cid in self.components:
            raise DuplicateIdError(cid, [self.components[cid]["path"], path])
        record = dict(metadata)
        record["path"] = path
        record["metadata_hash"] = metadata_hash(record)
        record["file_sha256"] = ""
        record["source"] = "ephemeral"
        self.components[cid] = record
        return record

    def remove_component(self, component_id: str) -> None:
        self.components.pop(component_id, None)


def _expected_dir(component_type: str) -> str:
    return {
        "agent": "AGENTS",
        "skill": "SKILLS",
        "tool": "TOOLS",
        "workflow": "WORKFLOWS",
        "rule": "RULES",
    }[component_type]


def _text_match(comp: dict[str, Any], text: str) -> bool:
    haystack = " ".join(
        [
            comp.get("id", ""),
            comp.get("name", ""),
            comp.get("description", ""),
            " ".join(comp.get("capabilities", [])),
            " ".join(comp.get("tags", [])),
            " ".join(comp.get("keywords", [])),
            comp.get("category", ""),
        ]
    ).lower()
    return all(term.lower() in haystack for term in text.split())


def compact_view(comp: dict[str, Any]) -> dict[str, Any]:
    """Compact metadata for discovery output (no instructions, no long text)."""
    return {
        "id": comp["id"],
        "name": comp["name"],
        "type": comp["type"],
        "category": comp["category"],
        "description": comp["description"],
        "capabilities": comp.get("capabilities", []),
        "tags": comp.get("tags", []),
        "keywords": comp.get("keywords", []),
        "status": comp.get("status", "stable"),
        "permissions": comp.get("permissions", {"grants": [], "requires": []}),
        "activation": comp.get("activation", {"mode": "agent"}),
        "has_entrypoints": bool((comp.get("entrypoints") or {}).get("tools")),
        "dependency_count": len(comp.get("dependencies", [])),
        "dependencies": [
            {"id": d["id"], "kind": d["kind"]} for d in comp.get("dependencies", [])
        ],
    }
