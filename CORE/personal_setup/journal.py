"""Append-only journal of activations and relevant operations.

Deliberately a single JSON Lines file per journal root (see ADR-005).  Every
line is a JSON object; no rewriting, no deletion.  Each record carries an
explicit sequence number and a monotonic timestamp so an auditor can verify
ordering without trusting file mtime.

Security: free-text fields are sanitized before writing.  Anything that looks
like a secret is redacted, long text is truncated, and control characters are
removed.  The journal MUST NOT become a secret store.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from .util import utc_now_iso

REDACTED = "[REDACTED]"
SECURITY_HOOK_NAMES = {
    "open_personalsetup_root",
    "active_scope",
    "list_active",
    "list_loaded",
    "read",
    "tool_manifest",
    "call_tool",
}
MAX_FIELD_LEN = 500
SECRET_PATTERNS = [
    re.compile("(?i)(?:^|[^a-z0-9])(?:sk|pk|rk)[-_][a-z0-9]{16,}"),
    re.compile("(?i)(?:api[_-]?key|token|secret|password|senha)[ \t]*[:=][ \t]*[^ \t]+"),
    re.compile("(?:^|[^A-Z0-9])AKIA[0-9A-Z]{16}"),
    re.compile("(?:^|[^A-Za-z0-9])ghp_[A-Za-z0-9]{20,}"),
    re.compile("eyJ[-A-Za-z0-9_]+[.][-A-Za-z0-9_]+[.][-A-Za-z0-9_]+"),
]


class JournalLockError(RuntimeError):
    pass


def redact(value: str) -> str:
    out = value
    for pat in SECRET_PATTERNS:
        out = pat.sub(REDACTED, out)
    return out


def sanitize(value: Any, *, max_len: int = MAX_FIELD_LEN) -> Any:
    if isinstance(value, str):
        cleaned = redact(value)
        cleaned = "".join(ch for ch in cleaned if ch == "\n" or ch == "\t" or ord(ch) >= 32)
        if len(cleaned) > max_len:
            cleaned = cleaned[:max_len] + "…[truncated]"
        return cleaned
    if isinstance(value, dict):
        return {str(k): sanitize(v, max_len=max_len) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if len(items) > 50:
            items = items[:50] + ["…[truncated]"]
        return [sanitize(v, max_len=max_len) for v in items]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return sanitize(str(value), max_len=max_len)


class Journal:
    """A JSONL journal.  Thread-safe within a process; append-only on disk."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._seq = self._read_last_seq()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _read_last_seq(self) -> int:
        if not self.path.exists():
            return 0
        last = 0
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    last = max(last, int(json.loads(line).get("seq", 0)))
                except (json.JSONDecodeError, ValueError):
                    continue
        return last

    def write(self, event: str, exec_id: str = "", /, **fields: Any) -> dict[str, Any]:
        execution_id = fields.pop("execution_id", exec_id)
        with self._lock:
            self._seq += 1
            record = {
                "seq": self._seq,
                "ts": utc_now_iso(),
                "monotonic_ns": time.monotonic_ns(),
                "event": event,
                "execution_id": execution_id,
            }
            record.update({k: sanitize(v) for k, v in fields.items()})
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            return record

    def read(
        self,
        *,
        execution_id: str | None = None,
        events: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        wanted = set(events) if events else None
        out: list[dict[str, Any]] = []
        if not self.path.exists():
            return out
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    out.append({"seq": None, "event": "journal.corrupt_line", "raw": sanitize(line)})
                    continue
                if execution_id and record.get("execution_id") != execution_id:
                    continue
                if wanted and record.get("event") not in wanted:
                    continue
                out.append(record)
        return out

    # -- integrity --------------------------------------------------------

    def digest(self) -> dict[str, Any]:
        """Digest of the journal as it stands now.

        Each record's canonical form is hashed and the hashes are folded into a
        chain, so the digest commits to the *sequence* and the *content* of every
        line.  Written at seal time, it makes later removal or reordering of
        records detectable by anyone who kept the seal -- the file itself stays
        plain JSONL (see ADR-005).
        """
        import hashlib

        chain = "genesis"
        count = 0
        last_seq = 0
        with self._lock:
            if self.path.exists():
                with self.path.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        count += 1
                        try:
                            last_seq = max(last_seq, int(json.loads(line).get("seq", 0)))
                        except (json.JSONDecodeError, ValueError):
                            pass
                        chain = hashlib.sha256((chain + "\n" + line).encode("utf-8")).hexdigest()
        return {
            "path": str(self.path),
            "records": count,
            "last_seq": last_seq,
            "chain": chain,
        }

    def seal(self) -> dict[str, Any]:
        """Record a seal line and return the digest of everything before it.

        The seal is itself a line in the journal, so the digest covers the whole
        file up to that point and the act of sealing is auditable too.
        """
        seal = self.digest()
        self.write(
            "journal.sealed",
            canonical_records=seal["records"],
            canonical_last_seq=seal["last_seq"],
            chain_sha256=seal["chain"],
        )
        return seal

    def stats(self, execution_id: str | None = None) -> dict[str, Any]:
        counts: dict[str, int] = {}
        records = self.read(execution_id=execution_id)
        for r in records:
            counts[r.get("event", "unknown")] = counts.get(r.get("event", "unknown"), 0) + 1
        return {"records": len(records), "by_event": dict(sorted(counts.items()))}
