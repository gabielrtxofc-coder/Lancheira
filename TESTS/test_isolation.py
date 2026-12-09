"""Execution isolation: scope enforcement, permission gating, audit trail."""

from __future__ import annotations

import unittest

from support import REPO_ROOT, RealRepoSession, TempRepo, permission_list

from personal_setup.errors import (
    ExecutionClosedError,
    PersonalSetupError,
    ScopeViolationError,
)
from personal_setup.permissions import (
    PermissionSet,
    enforce_activation,
    permission_matches,
)

MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."


class TestPermissionModel(unittest.TestCase):
    def test_wildcards(self):
        self.assertTrue(permission_matches("*", "anything:at-all"))
        self.assertTrue(permission_matches("filesystem:*", "filesystem:read"))
        self.assertFalse(permission_matches("filesystem:read", "filesystem:write"))
        self.assertFalse(permission_matches("filesystem:*", "network:http"))

    def test_denial_overrides_grant(self):
        perms = PermissionSet.from_iterable(["filesystem:*"])
        self.assertTrue(perms.holds("filesystem:read"))
        perms.remove("filesystem:read")
        self.assertFalse(perms.holds("filesystem:read"))
        self.assertTrue(perms.holds("filesystem:write"))

    def test_activation_requires_grants(self):
        from personal_setup.errors import PermissionDeniedError

        component = {"id": "x.y", "permissions": {"grants": ["filesystem:write"], "requires": []}}
        with self.assertRaises(PermissionDeniedError) as ctx:
            enforce_activation(component, PermissionSet.from_iterable(["component:read"]))
        self.assertEqual(ctx.exception.details["detail_code"], "MISSING_GRANTS")

    def test_consent_required_is_distinct(self):
        from personal_setup.errors import PermissionDeniedError

        component = {
            "id": "x.y",
            "permissions": {"grants": [], "requires": ["secret:read"]},
        }
        with self.assertRaises(PermissionDeniedError) as ctx:
            enforce_activation(component, PermissionSet.from_iterable(["component:read"]))
        self.assertEqual(ctx.exception.details["detail_code"], "CONSENT_REQUIRED")


class TestScopeEnforcement(unittest.TestCase):
    def setUp(self):
        self._ctx = RealRepoSession(permissions=permission_list())
        self.session = self._ctx.__enter__()
        self.execution = self.session.start_execution(MARKETING_TASK)
        self.execution.discover()
        self.execution.select(None, ids=["agent.marketing.copywriter"])
        self.execution.activate(["agent.marketing.copywriter"])

    def tearDown(self):
        self._ctx.__exit__(None, None, None)

    def _execution(self):
        return self.session, self.execution

    def test_read_of_discovered_but_inactive_component_is_blocked(self):
        session, execution = self._execution()
        try:
            with self.assertRaises(ScopeViolationError) as ctx:
                execution.read("agent.marketing.market-researcher")
            self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_ACTIVE")
            self.assertEqual(ctx.exception.details["registered"], True)
        finally:
            execution.close()

    def test_read_of_never_discovered_component_is_blocked(self):
        session, execution = self._execution()
        try:
            with self.assertRaises(ScopeViolationError):
                execution.read("agent.engineering.developer")
        finally:
            execution.close()

    def test_out_of_scope_read_is_journaled_as_security_event(self):
        session, execution = self._execution()
        try:
            with self.assertRaises(ScopeViolationError):
                execution.read("agent.engineering.developer")
            security = session.security_log.read(execution_id=execution.execution_id)
            self.assertTrue(any(e["event"] == "security.denied" for e in security))
            denied = [e for e in security if e["event"] == "security.denied"][0]
            self.assertEqual(denied["code"], "COMPONENT_NOT_ACTIVE")
            self.assertEqual(denied["component_id"], "agent.engineering.developer")
        finally:
            execution.close()

    def test_active_component_reads_normally(self):
        session, execution = self._execution()
        try:
            payload = execution.read("agent.marketing.copywriter")
            self.assertIn("Instructions", payload["content"])
        finally:
            execution.close()

    def test_unknown_component_reports_unknown_not_inactive(self):
        session, execution = self._execution()
        try:
            with self.assertRaises(ScopeViolationError) as ctx:
                execution.read("agent.ghost.component")
            self.assertEqual(ctx.exception.details["detail_code"], "UNKNOWN_COMPONENT")
        finally:
            execution.close()

    def test_closed_execution_rejects_everything(self):
        session, execution = self._execution()
        execution.close()
        for call in (
            lambda: execution.read("agent.marketing.copywriter"),
            lambda: execution.discover(),
            lambda: execution.activate(["agent.marketing.copywriter"]),
            lambda: execution.list_active(),
            lambda: execution.tool_manifest(),
        ):
            with self.assertRaises(ExecutionClosedError):
                call()

    def test_close_revokes_active_components(self):
        session, execution = self._execution()
        self.assertTrue(execution.active)
        result = execution.close()
        self.assertTrue(result["closed"])
        self.assertTrue(result["components_activated"])
        self.assertEqual(execution.active, {})

    def test_double_close_is_idempotent(self):
        session, execution = self._execution()
        execution.close()
        second = execution.close()
        self.assertTrue(second["already_closed"])


class TestToolGate(unittest.TestCase):
    def test_tool_manifest_lists_only_active_tools(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            execution.activate(["agent.marketing.copywriter"])
            manifest = execution.tool_manifest()
            self.assertEqual(manifest["tools"], [])
            execution.close()

    def test_tool_call_requires_active_component(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            execution.activate(["agent.marketing.copywriter"])
            with self.assertRaises(ScopeViolationError) as ctx:
                execution.call_tool("market_research_tool", {"category": "a", "question": "b"})
            self.assertEqual(ctx.exception.details["detail_code"], "TOOL_NOT_AVAILABLE")
            execution.close()

    def test_tool_call_requires_tools_execute_permission(self):
        with RealRepoSession() as session:
            execution = session.start_execution(
                MARKETING_TASK,
                permissions=[
                    "component:read",
                    "component:activate",
                    "execution:manage",
                    "task:intent",
                    "network:http",
                ],
            )
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            execution.activate(["agent.marketing.copywriter"])
            with self.assertRaises(ScopeViolationError) as ctx:
                execution.call_tool("market_research_tool", {"category": "a", "question": "b"})
            self.assertEqual(ctx.exception.details["detail_code"], "PERMISSION_NOT_HELD")
            execution.close()

    def test_invalid_arguments_are_rejected_before_handler_runs(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            execution.activate(
                ["agent.marketing.copywriter"],
                include_optional_justified_by={"tool.marketing.market-research-tool": "teste"},
            )
            with self.assertRaises(ScopeViolationError) as ctx:
                execution.call_tool("market_research_tool", {"category": "a"})
            self.assertEqual(ctx.exception.details["detail_code"], "TOOL_INVALID_ARGUMENTS")
            self.assertEqual(execution.tool_invocations, [])
            execution.close()

    def test_handler_missing_is_reported_not_faked(self):
        from personal_setup.execution import TOOL_HANDLERS, register_tool_handler

        with TempRepo() as repo:
            repo.add_component(
                cid="tool.test.declared-only",
                ctype="tool",
                category="test",
                grants=["component:read", "tools:execute"],
                entrypoints=(
                    "entrypoints:\n"
                    "  mcp:\n"
                    "    - name: declared_only_tool\n"
                    "      description: has no handler\n"
                    "      input_schema:\n"
                    "        type: object"
                ),
            )
            session = repo.session()
            execution = session.start_execution(
                "tool handler test",
                explicit={"capabilities": ["test-capability"]},
            )
            execution.discover()
            execution.select(None, ids=["tool.test.declared-only"])
            execution.activate(["tool.test.declared-only"])
            self.assertIn("declared_only_tool", [t["name"] for t in execution.tool_manifest()["tools"]])
            if "declared_only_tool" in TOOL_HANDLERS:
                del TOOL_HANDLERS["declared_only_tool"]
            with self.assertRaises(ScopeViolationError) as ctx:
                execution.call_tool("declared_only_tool", {})
            self.assertEqual(ctx.exception.details["detail_code"], "TOOL_HANDLER_MISSING")
            self.assertEqual(session.executed_tool_calls, 0)
            execution.close()


class TestExecutionLifecycle(unittest.TestCase):
    def test_execution_requires_execution_manage(self):
        from personal_setup.errors import PermissionDeniedError

        with RealRepoSession(permissions=["component:read"]) as session:
            with self.assertRaises(PermissionDeniedError):
                session.start_execution(MARKETING_TASK)

    def test_execution_profiles_are_isolated(self):
        with RealRepoSession() as session:
            first = session.start_execution(MARKETING_TASK)
            second = session.start_execution("Analise e corrija um erro de código")
            first.discover()
            first.select(None, ids=["agent.marketing.copywriter"])
            second.discover()
            first.activate(["agent.marketing.copywriter"])
            self.assertNotIn("agent.marketing.copywriter", second.active)
            second.close()
            self.assertIn("agent.marketing.copywriter", first.active)
            first.close()

    def test_denials_do_not_corrupt_the_execution(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            execution.activate(["agent.marketing.copywriter"])
            for _ in range(3):
                try:
                    execution.read("agent.engineering.debugger")
                except ScopeViolationError:
                    pass
            self.assertEqual(execution.counters["denied_operations"], 3)
            self.assertIn("agent.marketing.copywriter", execution.active)
            payload = execution.read("agent.marketing.copywriter")
            self.assertIn("Instructions", payload["content"])
            execution.close()


if __name__ == "__main__":
    unittest.main()
