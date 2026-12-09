"""Personal Setup runtime — modular capability library for AI agents.

Quick start (Python)::

    from personal_setup import open_session
    from personal_setup.policy import HostPolicy

    # The host decides the authority ceiling; agents only ever narrow it.
    session = open_session("/path/to/repo", policy=HostPolicy.restrictive())
    execution = session.start_execution("Desenvolva uma campanha de anúncios")
    found = execution.discover()
    selection = execution.select(found)          # carries its discovery receipt
    execution.activate([s["id"] for s in selection.selected])
    print(execution.read(selection.selected[0]["id"])["content"])
    execution.close()

Quick start (MCP/JSON)::

    from personal_setup import mcp
    facade = mcp.McpFacade()
    print(facade.handle("ps_describe"))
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
from .mcp import McpFacade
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
from .session import PersonalSetupSession, open_session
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
    "McpFacade",
    "MetadataValidationError",
    "PermissionDeniedError",
    "PersonalSetupError",
    "PERMISSION_PROFILES",
    "PersonalSetupSession",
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
    "open_session",
    "parse_simple_yaml",
    "register_tool_handler",
    "select",
    "start_execution",
    "validate_metadata",
]
