"""Small shared helpers: deterministic JSON, paths, hashing, time."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

SPEC_VERSION = "1.0.0"
RUNTIME_VERSION = "0.1.0"


def dumps_canonical(obj: Any) -> str:
    """Deterministic JSON: sorted keys, no spaces, ASCII only."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def utc_now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def registry_root_from_any(path: str | os.PathLike[str] | None = None) -> Path:
    """Locate the repository root (the directory that contains REGISTRY/ and CORE/).

    Resolution order:
    1. explicit ``path`` argument;
    2. ``PERSONAL_SETUP_ROOT`` environment variable;
    3. walk upwards from this file.
    """
    if path is not None:
        root = Path(path).expanduser().resolve()
        if not (root / "REGISTRY").is_dir() and (root / "REGISTRY.json").exists():
            return root
        return root
    env = os.environ.get("PERSONAL_SETUP_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    here = Path(__file__).resolve()
    for candidate in [here.parent, *here.parents]:
        if (candidate / "REGISTRY" / "index.json").exists() or (candidate / "REGISTRY.json").exists():
            return candidate
        if (candidate / "CORE" / "personal_setup").is_dir():
            return candidate
    raise RuntimeError(
        "Could not locate the Personal Setup root. Set PERSONAL_SETUP_ROOT or pass root explicitly."
    )


def registry_file(root: Path) -> Path:
    return root / "REGISTRY" / "index.json"


def registry_lock_file(root: Path) -> Path:
    return root / "REGISTRY" / "index.lock.json"


def safe_relpath(root: Path, candidate: str) -> Path:
    """Resolve ``candidate`` inside ``root``; raise ValueError if it escapes.

    ``Path.resolve()`` follows symlinks, so this also rejects a link that points
    outside the root.  An absolute ``candidate`` is rejected outright: a relative
    path is the only thing the index is allowed to carry.
    """
    if not candidate or os.path.isabs(candidate):
        raise ValueError(f"Path must be relative to the repository root: {candidate!r}")
    base = Path(root).resolve()
    p = (base / candidate).resolve()
    try:
        p.relative_to(base)
    except ValueError as exc:
        raise ValueError(f"Path escapes repository root: {candidate}") from exc
    return p


def path_is_contained(root: Path, path: Path) -> bool:
    """True when ``path`` (already resolved) lives inside ``root``."""
    base = Path(root).resolve()
    try:
        Path(path).resolve().relative_to(base)
    except (ValueError, OSError):
        return False
    return True
