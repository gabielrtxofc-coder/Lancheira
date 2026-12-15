"""Personal Setup runtime — modular capability library for AI agents.

Quick start (Python)::

    from personal_setup import open_runtime
    from personal_setup.policy import HostPolicy

    # The host decides the authority ceiling; agents only ever narrow it.
    runtime = open_runtime("/path/to/repo", policy=HostPolicy.restrictive())
    execution = runtime.start_execution("Desenvolva uma campanha de anúncios")
    found = execution.discover()
    selection = execution.select(found)          # carries its discovery receipt
    execution.activate([s["id"] for s in selection.selected])
    print(execution.read(selection.selected[0]["id"])["content"])
    execution.close()                            # revokes the execution scope
"""

from __future__ import annotations

from .discovery import Candidate, DiscoveryResult, SelectionResult, discover, select
from .errors import (
    AuthorityError,
    DependencyError,
    DuplicateIdError,
    ExecutionClosedError,
    MetadataValidationError,
    PermissionDeniedError,
    PersonalSetupError,
    ReceiptError,
    RegistryError,
    ScopeViolationError,
    UnavailableComponentError,
    UnknownComponentError,
)
from .execution import Execution, register_tool_handler, start_execution
from .metadata import (
    COMPONENT_TYPES,
    METADATA_FENCE,
    extract_metadata_block,
    load_component_file,
    parse_simple_yaml,
    validate_metadata,
)
from .policy import PERMISSION_PROFILES, DiscoveryReceipt, HostPolicy, ReceiptLedger
from .registry import CapabilityRegistry, FilterSpec, compact_view
from .runtime import PersonalSetupRuntime, open_runtime
from .task import HeuristicTaskAnalyzer, TaskSpec
from .util import RUNTIME_VERSION, SPEC_VERSION

__version__ = RUNTIME_VERSION

__all__ = [
    "AuthorityError",
    "Candidate",
    "CapabilityRegistry",
    "COMPONENT_TYPES",
    "DependencyError",
    "DiscoveryReceipt",
    "DiscoveryResult",
    "DuplicateIdError",
    "Execution",
    "HostPolicy",
    "ExecutionClosedError",
    "FilterSpec",
    "HeuristicTaskAnalyzer",
    "METADATA_FENCE",
    "MetadataValidationError",
    "PermissionDeniedError",
    "PersonalSetupError",
    "PERMISSION_PROFILES",
    "PersonalSetupRuntime",
    "ReceiptError",
    "ReceiptLedger",
    "RUNTIME_VERSION",
    "RegistryError",
    "SPEC_VERSION",
    "ScopeViolationError",
    "UnavailableComponentError",
    "SelectionResult",
    "TaskSpec",
    "UnknownComponentError",
    "__version__",
    "compact_view",
    "discover",
    "extract_metadata_block",
    "load_component_file",
    "open_runtime",
    "parse_simple_yaml",
    "register_tool_handler",
    "select",
    "start_execution",
    "validate_metadata",
]
