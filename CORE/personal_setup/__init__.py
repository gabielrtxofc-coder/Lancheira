"""Personal Setup runtime — modular capability library for AI agents.

Quick start (Python)::

    from personal_setup import open_session

    session = open_session("/path/to/repo")
    execution = session.start_execution("Desenvolva uma campanha de anúncios")
    found = execution.discover()
    selection = execution.select(found.candidates)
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
    DependencyError,
    DuplicateIdError,
    ExecutionClosedError,
    MetadataValidationError,
    PermissionDeniedError,
    PersonalSetupError,
    RegistryError,
    ScopeViolationError,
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
from .registry import CapabilityRegistry, FilterSpec, compact_view
from .session import PersonalSetupSession, open_session
from .task import HeuristicTaskAnalyzer, TaskSpec
from .util import RUNTIME_VERSION, SPEC_VERSION

__version__ = RUNTIME_VERSION

__all__ = [
    "Candidate",
    "CapabilityRegistry",
    "COMPONENT_TYPES",
    "DependencyError",
    "DiscoveryResult",
    "DuplicateIdError",
    "Execution",
    "ExecutionClosedError",
    "FilterSpec",
    "HeuristicTaskAnalyzer",
    "METADATA_FENCE",
    "McpFacade",
    "MetadataValidationError",
    "PermissionDeniedError",
    "PersonalSetupError",
    "PersonalSetupSession",
    "RUNTIME_VERSION",
    "RegistryError",
    "SPEC_VERSION",
    "ScopeViolationError",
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
