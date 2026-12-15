"""Execution isolation and the tool gate, exercised on the fixture catalog."""

from __future__ import annotations

import unittest

from support import (
    DEFAULT_PERMISSIONS,
    ECHO_TOOL_NAME,
    FIXTURE_TOOL,
    FIXTURE_WRITER,
    TempRepo,
    add_standard_catalog,
    register_echo_handler,
)

from personal_setup.errors import (
    ExecutionClosedError,
    ScopeViolationError,
)
from personal_setup.execution import TOOL_HANDLERS


class IsolationCase(unittest.TestCase):
    """A runtime with the writer (plus its skill chain) activated."""

    def setUp(self):
        self.repo = TempRepo()
        add_standard_catalog(self.repo)
        register_echo_handler()
        self.runtime = self.repo.runtime(permissions=DEFAULT_PERMISSIONS)
        self.execution = self.runtime.start_execution("fixture isolation task")
        self.execution.discover(explicit={"capabilities": ["writing-capability"]})
        self.execution.select(None, ids=[FIXTURE_WRITER])
        self.execution.activate([FIXTURE_WRITER])

    def tearDown(self):
        if not self.execution.closed:
            self.execution.close(reason="teardown")
        TOOL_HANDLERS.pop(ECHO_TOOL_NAME, None)
        self.repo.cleanup()


class TestScopeEnforcement(IsolationCase):
    def test_read_of_selected_but_inactive_component_is_blocked(self):
        # the builder is registered but was not activated in this scope
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.read("agent.test.builder")
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_ACTIVE")
        self.assertEqual(ctx.exception.details["registered"], True)

    def test_read_of_never_discovered_component_is_blocked(self):
        with self.assertRaises(ScopeViolationError):
            self.execution.read("agent.test.builder")

    def test_out_of_scope_read_is_journaled_as_security_event(self):
        with self.assertRaises(ScopeViolationError):
            self.execution.read("agent.test.builder")
        security = self.runtime.security_log.read(execution_id=self.execution.execution_id)
        denied = [e for e in security if e["event"] == "security.denied"]
        self.assertTrue(denied)
        self.assertEqual(denied[0]["code"], "COMPONENT_NOT_ACTIVE")
        self.assertEqual(denied[0]["component_id"], "agent.test.builder")

    def test_active_component_reads_normally(self):
        payload = self.execution.read(FIXTURE_WRITER)
        self.assertIn("Test instructions.", payload["content"])

    def test_unknown_component_reports_unknown_not_inactive(self):
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.read("agent.test.ghost")
        self.assertEqual(ctx.exception.details["detail_code"], "UNKNOWN_COMPONENT")

    def test_closed_execution_rejects_everything(self):
        self.execution.close()
        for call in (
            lambda: self.execution.read(FIXTURE_WRITER),
            lambda: self.execution.discover(),
            lambda: self.execution.activate([FIXTURE_WRITER]),
            lambda: self.execution.list_active(),
            lambda: self.execution.tool_manifest(),
        ):
            with self.assertRaises(ExecutionClosedError):
                call()

    def test_close_revokes_active_components(self):
        self.assertTrue(self.execution.active)
        result = self.execution.close()
        self.assertTrue(result["closed"])
        self.assertTrue(result["components_activated"])
        self.assertEqual(self.execution.active, {})

    def test_double_close_is_idempotent(self):
        self.execution.close()
        second = self.execution.close()
        self.assertTrue(second["already_closed"])


class TestToolGate(IsolationCase):
    def _activate_tool(self):
        self.execution.discover(explicit={"capabilities": ["echo-capability"]})
        self.execution.select(None, ids=[FIXTURE_TOOL])
        self.execution.activate([FIXTURE_TOOL])

    def test_tool_manifest_lists_only_active_tools(self):
        manifest = self.execution.tool_manifest()
        self.assertEqual(manifest["tools"], [])
        self._activate_tool()
        manifest = self.execution.tool_manifest()
        self.assertEqual([t["name"] for t in manifest["tools"]], [ECHO_TOOL_NAME])

    def test_tool_call_requires_active_component(self):
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.call_tool(ECHO_TOOL_NAME, {"value": "x"})
        self.assertEqual(ctx.exception.details["detail_code"], "TOOL_NOT_AVAILABLE")

    def test_tool_call_requires_tools_execute_permission(self):
        runtime = self.repo.runtime(
            permissions=[
                "component:read",
                "component:activate",
                "execution:manage",
                "task:intent",
            ]
        )
        execution = runtime.start_execution("fixture tool task")
        execution.discover(explicit={"capabilities": ["echo-capability"]})
        selection = execution.select(None, ids=[FIXTURE_TOOL])
        # the tool grants tools:execute, which this execution does not hold
        self.assertEqual(selection.selected, [])
        with self.assertRaises(ScopeViolationError):
            execution.call_tool(ECHO_TOOL_NAME, {"value": "x"})
        execution.close()

    def test_valid_call_returns_handler_output(self):
        self._activate_tool()
        result = self.execution.call_tool(ECHO_TOOL_NAME, {"value": "hello"})
        self.assertEqual(result["output"], {"echo": "hello"})
        self.assertEqual(self.runtime.executed_tool_calls, 1)

    def test_invalid_arguments_are_rejected_before_handler_runs(self):
        self._activate_tool()
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.call_tool(ECHO_TOOL_NAME, {"value": "x" * 65})
        self.assertEqual(ctx.exception.details["detail_code"], "TOOL_INVALID_ARGUMENTS")
        self.assertEqual(self.execution.tool_invocations, [])
        with self.assertRaises(ScopeViolationError):
            self.execution.call_tool(ECHO_TOOL_NAME, {"other": 1})

    def test_handler_missing_is_reported_not_faked(self):
        self.repo.add_component(
            cid="tool.test.declared-only",
            ctype="tool",
            category="test",
            grants=["component:read", "tools:execute"],
            entrypoints=(
                "entrypoints:\n"
                "  tools:\n"
                "    - name: declared_only_tool\n"
                "      description: has no handler\n"
                "      input_schema:\n"
                "        type: object"
            ),
        )
        self.runtime.rebuild_registry()
        registry = self.repo.runtime()
        execution = registry.start_execution("tool handler test")
        execution.discover(explicit={"capabilities": ["test-capability"]})
        execution.select(None, ids=["tool.test.declared-only"])
        execution.activate(["tool.test.declared-only"])
        self.assertIn("declared_only_tool", [t["name"] for t in execution.tool_manifest()["tools"]])
        TOOL_HANDLERS.pop("declared_only_tool", None)
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.call_tool("declared_only_tool", {})
        self.assertEqual(ctx.exception.details["detail_code"], "TOOL_HANDLER_MISSING")
        self.assertEqual(registry.executed_tool_calls, 0)
        execution.close()


class TestExecutionLifecycle(unittest.TestCase):
    def setUp(self):
        self.repo = TempRepo()
        add_standard_catalog(self.repo)

    def tearDown(self):
        self.repo.cleanup()

    def test_execution_requires_execution_manage(self):
        from personal_setup.errors import PermissionDeniedError

        runtime = self.repo.runtime(permissions=["component:read"])
        with self.assertRaises(PermissionDeniedError):
            runtime.start_execution("fixture task")

    def test_execution_profiles_are_isolated(self):
        runtime = self.repo.runtime()
        first = runtime.start_execution("fixture isolation task")
        second = runtime.start_execution("fixture isolation task two")
        first.discover(explicit={"capabilities": ["writing-capability"]})
        first.select(None, ids=[FIXTURE_WRITER])
        second.discover(explicit={"capabilities": ["writing-capability"]})
        first.activate([FIXTURE_WRITER])
        self.assertNotIn(FIXTURE_WRITER, second.active)
        second.close()
        self.assertIn(FIXTURE_WRITER, first.active)
        first.close()

    def test_denials_do_not_corrupt_the_execution(self):
        runtime = self.repo.runtime()
        execution = runtime.start_execution("fixture isolation task")
        execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(None, ids=[FIXTURE_WRITER])
        execution.activate([FIXTURE_WRITER])
        for _ in range(3):
            try:
                execution.read("agent.test.builder")
            except ScopeViolationError:
                pass
        self.assertEqual(execution.counters["denied_operations"], 3)
        self.assertIn(FIXTURE_WRITER, execution.active)
        payload = execution.read(FIXTURE_WRITER)
        self.assertIn("Test instructions.", payload["content"])
        execution.close()


if __name__ == "__main__":
    unittest.main()
