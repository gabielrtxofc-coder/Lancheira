"""Error hierarchy for the Personal Setup runtime.

All failures raised by the runtime are subclasses of :class:`PersonalSetupError`
so that an integrating agent can catch one type and inspect ``code`` and
``details``.  Errors never carry tracebacks to the caller: they are data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PersonalSetupError(Exception):
    """Base error. ``code`` is a stable machine-readable identifier."""

    code: str = "PS_ERROR"
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message or self.code)

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"[{self.code}] {self.message}"

    @property
    def detail_code(self) -> str:
        return str(self.details.get("detail_code", ""))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            out["details"] = self.details
        return out


class RegistryError(PersonalSetupError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__("REGISTRY_ERROR", message, details or {})


class MetadataValidationError(PersonalSetupError):
    """Invalid component metadata (structural or semantic)."""

    def __init__(
        self,
        message: str,
        *,
        component_id: str | None = None,
        errors: list[str] | None = None,
        details: dict[str, Any] | None = None,
    ):
        d = dict(details or {})
        if component_id:
            d["component_id"] = component_id
        if errors:
            d["errors"] = errors
        super().__init__("METADATA_INVALID", message, d)


class DuplicateIdError(PersonalSetupError):
    def __init__(self, component_id: str, locations: list[str]):
        super().__init__(
            "DUPLICATE_ID",
            f"Component id {component_id!r} is declared in more than one file.",
            {"component_id": component_id, "locations": locations},
        )


class UnknownComponentError(PersonalSetupError):
    def __init__(self, component_id: str):
        super().__init__(
            "UNKNOWN_COMPONENT",
            f"Component {component_id!r} is not registered.",
            {"component_id": component_id},
        )


class DependencyError(PersonalSetupError):
    """Dependency resolution failed (missing / cycle / conflict / permission)."""

    def __init__(
        self,
        message: str,
        *,
        parent: str | None = None,
        depends_on: str | None = None,
        detail_code: str = "DEPENDENCY_UNRESOLVED",
        details: dict[str, Any] | None = None,
    ):
        d = dict(details or {})
        if parent:
            d["component"] = parent
        if depends_on:
            d["depends_on"] = depends_on
        d["detail_code"] = detail_code
        super().__init__("DEPENDENCY_ERROR", message, d)


class PermissionDeniedError(PersonalSetupError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        d = dict(details or {})
        d.setdefault("detail_code", "PERMISSION_DENIED")
        super().__init__("PERMISSION_DENIED", message, d)


class AuthorityError(PersonalSetupError):
    """A grant was requested by a party that does not own that authority.

    Distinct from :class:`PermissionDeniedError` on purpose: this is not "the
    caller lacks a permission", it is "the caller tried to *create* one".
    """

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        d = dict(details or {})
        d.setdefault("detail_code", "AUTHORITY_VIOLATION")
        super().__init__("AUTHORITY_VIOLATION", message, d)


class ScopeViolationError(PersonalSetupError):
    """An operation crossed the enforced execution boundary."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        d = dict(details or {})
        d.setdefault("detail_code", "SCOPE_VIOLATION")
        super().__init__("SCOPE_VIOLATION", message, d)


class ReceiptError(PersonalSetupError):
    """A discovery receipt was missing, forged, expired, replayed or mis-scoped."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        d = dict(details or {})
        d.setdefault("detail_code", "RECEIPT_INVALID")
        super().__init__("RECEIPT_INVALID", message, d)


class UnavailableComponentError(PersonalSetupError):
    """A component exists but is not available (disabled/deprecated)."""

    def __init__(
        self,
        component_id: str,
        status: str,
        *,
        operation: str = "",
        details: dict[str, Any] | None = None,
    ):
        d = dict(details or {})
        d["component_id"] = component_id
        d["status"] = status
        if operation:
            d["operation"] = operation
        d.setdefault("detail_code", "COMPONENT_DISABLED")
        super().__init__(
            "COMPONENT_UNAVAILABLE",
            f"Component {component_id!r} has status {status!r} and is not available "
            f"for {operation or 'any operation'}.",
            d,
        )


class ExecutionClosedError(PersonalSetupError):
    def __init__(self, execution_id: str):
        super().__init__(
            "EXECUTION_CLOSED",
            f"Execution {execution_id!r} is closed and accepts no further operations.",
            {"execution_id": execution_id, "detail_code": "EXECUTION_CLOSED"},
        )


class SessionClosedError(PersonalSetupError):
    """The session was closed by the host; it accepts no further operations."""

    def __init__(self, session_id: str, *, operation: str = ""):
        details: dict[str, Any] = {"session_id": session_id, "detail_code": "SESSION_CLOSED"}
        if operation:
            details["operation"] = operation
        super().__init__(
            "SESSION_CLOSED",
            f"Session {session_id!r} is closed and accepts no further operations.",
            details,
        )
