"""Agent Integration Contract: MCP facade, parameter validation, receipts, audit."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from support import REPO_ROOT

from personal_setup.mcp import PERMISSION_PROFILES, McpFacade
from personal_setup.policy import HostPolicy, profile_permissions
from personal_setup.session import PersonalSetupSession

MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."


class FacadeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-mcp-")
        # The host states its authority; the agent-facing facade can only narrow it.
        self.policy = HostPolicy(
            authority=profile_permissions("operator"),
            default_profile="default",
            grantable=profile_permissions("operator"),
            label="test-host",
        )
        self.session = PersonalSetupSession(
            REPO_ROOT, journal_root=Path(self.tmp.name), policy=self.policy
        )
        self.facade = McpFacade(self.session)

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, method: str, **params):
        return self.facade.handle(method, params)

    def discover(self, execution_id: str, **kwargs) -> dict:
        """Discover inside an execution and return the result with its receipt."""
        result = self.call("ps_discover", task=MARKETING_TASK, execution_id=execution_id, **kwargs)
        self.assertTrue(result["ok"], result)
        return result

    def select(self, execution_id: str, discovered: dict, **kwargs) -> dict:
        return self.call(
            "ps_select",
            execution_id=execution_id,
            candidate_ids=[c["id"] for c in discovered["candidates"]],
            discovery_receipt=discovered["discovery_receipt"]["receipt"],
            **kwargs,
        )


class TestManifest(FacadeTestCase):
    def test_manifest_is_json_serialisable_and_model_agnostic(self):
        manifest = self.facade.manifest()
        json.dumps(manifest)
        self.assertEqual(manifest["name"], "personal-setup")
        self.assertGreaterEqual(len(manifest["tools"]), 12)
        names = {t["name"] for t in manifest["tools"]}
        for expected in {
            "ps_describe",
            "ps_registry_query",
            "ps_discover",
            "ps_start_execution",
            "ps_select",
            "ps_plan",
            "ps_activate",
            "ps_read",
            "ps_list_active",
            "ps_tools",
            "ps_call_tool",
            "ps_status",
            "ps_close",
        }:
            self.assertIn(expected, names)

    def test_every_tool_declares_an_input_schema(self):
        for tool in self.facade.manifest()["tools"]:
            self.assertEqual(tool["input_schema"]["type"], "object")
            self.assertIn("description", tool)
            self.assertTrue(tool["description"])

    def test_manifest_is_small(self):
        """The whole tool surface must fit in a prompt without bloat."""
        manifest_bytes = len(json.dumps(self.facade.manifest()).encode())
        self.assertLess(manifest_bytes, 20_000)

    def test_profiles_are_documented(self):
        self.assertIn("default", PERMISSION_PROFILES)
        self.assertIn("readonly", PERMISSION_PROFILES)


class TestHandshakeAndDiscovery(FacadeTestCase):
    def test_describe(self):
        result = self.call("ps_describe")
        self.assertTrue(result["ok"])
        self.assertIn("personal_setup", result)
        self.assertGreater(result["personal_setup"]["components"], 10)
        self.assertTrue(result["personal_setup"]["integrity_ok"])

    def test_registry_query(self):
        result = self.call("ps_registry_query", category="marketing")
        self.assertTrue(result["ok"])
        self.assertTrue(result["components"])
        self.assertTrue(all(c["category"] == "marketing" for c in result["components"]))
        self.assertNotIn("content", result["components"][0])

    def test_discover_returns_metadata_only(self):
        started = self.call("ps_start_execution", task=MARKETING_TASK, profile="default")
        self.assertTrue(started["ok"], started)
        result = self.call(
            "ps_discover", task=MARKETING_TASK, execution_id=started["execution_id"]
        )
        self.assertTrue(result["ok"])
        self.assertTrue(result["candidates"])
        self.assertNotIn("## Instructions", json.dumps(result))
        self.assertGreater(result["ignored"], 0)

    def test_invalid_params_are_rejected(self):
        result = self.call("ps_discover", tasks="typo in the parameter name")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "INVALID_PARAMS")

    def test_unknown_method(self):
        result = self.call("ps_teleport")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "UNKNOWN_METHOD")

    def test_handle_json_round_trip(self):
        payload = json.dumps({"method": "ps_describe", "params": {}})
        parsed = json.loads(self.facade.handle_json(payload))
        self.assertTrue(parsed["ok"])


def session_component_grants(session, component_id: str) -> list[str]:
    return session.registry.get(component_id)["permissions"]["grants"]


class TestExecutionFlow(FacadeTestCase):
    def _execution(self, profile: str = "operator") -> str:
        result = self.call("ps_start_execution", task=MARKETING_TASK, profile=profile)
        self.assertTrue(result["ok"], result)
        return result["execution_id"]

    def test_full_flow(self):
        execution_id = self._execution()
        discovered = self.call(
            "ps_discover", task=MARKETING_TASK, execution_id=execution_id
        )
        self.assertTrue(discovered["ok"], discovered)
        self.assertIn("discovery_receipt", discovered)
        candidate_ids = [c["id"] for c in discovered["candidates"]]
        selected = self.call(
            "ps_select",
            execution_id=execution_id,
            candidate_ids=candidate_ids,
            discovery_receipt=discovered["discovery_receipt"]["receipt"],
        )
        self.assertTrue(selected["ok"], selected)
        selected_ids = selected["selected_ids"]
        plan = self.call("ps_plan", execution_id=execution_id, component_ids=selected_ids)
        self.assertTrue(plan["ok"], plan)
        activated = self.call(
            "ps_activate", execution_id=execution_id, component_ids=selected_ids
        )
        self.assertTrue(activated["ok"], activated)
        active = self.call("ps_list_active", execution_id=execution_id)
        self.assertTrue(active["ok"])
        self.assertTrue(active["components"])
        first = active["components"][0]["id"]
        read = self.call("ps_read", execution_id=execution_id, component_id=first)
        self.assertTrue(read["ok"])
        self.assertIn("content", read)
        status = self.call("ps_status", execution_id=execution_id)
        self.assertTrue(status["ok"])
        self.assertGreater(status["metrics"]["components_loaded"], 0)
        closed = self.call("ps_close", execution_id=execution_id)
        self.assertTrue(closed["ok"])
        after = self.call("ps_read", execution_id=execution_id, component_id=first)
        self.assertFalse(after["ok"])
        self.assertEqual(after["error"]["code"], "EXECUTION_CLOSED")

    def test_activation_without_discovery_is_refused(self):
        execution_id = self._execution()
        result = self.call(
            "ps_activate",
            execution_id=execution_id,
            component_ids=["agent.marketing.copywriter"],
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["details"]["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")

    def test_read_before_activation_is_refused(self):
        execution_id = self._execution()
        discovered = self.discover(execution_id)
        self.select(execution_id, discovered)
        result = self.call(
            "ps_read", execution_id=execution_id, component_id="agent.marketing.copywriter"
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "SCOPE_VIOLATION")

    def test_unknown_execution(self):
        result = self.call("ps_read", execution_id="exec.does.not.exist", component_id="x")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "UNKNOWN_EXECUTION")

    def test_readonly_profile_cannot_activate(self):
        execution_id = self._execution(profile="readonly")
        discovered = self.discover(execution_id)
        selected = self.select(execution_id, discovered)
        # a readonly execution can select read-only components but activate nothing
        self.assertTrue(
            all(
                session_component_grants(self.session, cid) == ["component:read"]
                for cid in selected["selected_ids"]
            ),
            selected["selected_ids"],
        )
        self.assertNotIn("agent.marketing.copywriter", selected["selected_ids"])
        result = self.call(
            "ps_activate",
            execution_id=execution_id,
            component_ids=["agent.marketing.copywriter"],
        )
        self.assertFalse(result["ok"])

    def test_tool_surface(self):
        execution_id = self._execution()
        discovered = self.discover(execution_id)
        self.select(execution_id, discovered)
        self.call(
            "ps_activate",
            execution_id=execution_id,
            component_ids=["agent.marketing.copywriter"],
            include_optional_justified_by={"tool.marketing.market-research-tool": "teste"},
        )
        tools = self.call("ps_tools", execution_id=execution_id)
        self.assertTrue(tools["ok"])
        names = {t["name"] for t in tools["tools"]}
        self.assertIn("market_research_tool", names)
        called = self.call(
            "ps_call_tool",
            execution_id=execution_id,
            name="market_research_tool",
            arguments={"category": "curso", "question": "objeções"},
        )
        self.assertTrue(called["ok"], called)
        self.assertIn("segments", called["output"])
        bad = self.call(
            "ps_call_tool",
            execution_id=execution_id,
            name="market_research_tool",
            arguments={"category": "x"},
        )
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"]["details"]["detail_code"], "TOOL_INVALID_ARGUMENTS")


class TestNoReceiptWaiver(FacadeTestCase):
    """The old env-var waiver is gone: it bypassed the receipt check entirely."""

    def test_environment_variable_cannot_bypass_receipts(self):
        import os

        execution_id = self.call(
            "ps_start_execution", task=MARKETING_TASK, profile="operator"
        )["execution_id"]
        self.discover(execution_id)
        before = self.call(
            "ps_activate", execution_id=execution_id,
            component_ids=["agent.marketing.copywriter"],
        )
        self.assertFalse(before["ok"])

        os.environ["PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION"] = "1"
        try:
            after = self.call(
                "ps_activate", execution_id=execution_id,
                component_ids=["agent.marketing.copywriter"],
            )
        finally:
            del os.environ["PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION"]
        self.assertFalse(after["ok"], after)
        # Discovery *presented* the component (so it is not "undiscovered"), but
        # nothing selected it -- which is exactly the distinction the two codes
        # carry.  Either way the env var changes nothing.
        self.assertEqual(
            after["error"]["details"]["detail_code"], "COMPONENT_NOT_SELECTED"
        )
        events = [e["event"] for e in self.session.journal.read(execution_id=execution_id)]
        self.assertNotIn("contract.receipts_waived", events)


class TestFacadeAudit(FacadeTestCase):
    def test_refusals_reach_the_security_journal(self):
        execution_id = self.call("ps_start_execution", task=MARKETING_TASK)["execution_id"]
        self.call("ps_read", execution_id=execution_id, component_id="agent.marketing.copywriter")
        records = self.session.security_log.read(execution_id=execution_id)
        self.assertTrue(records)
        self.assertEqual(records[-1]["event"], "security.denied")

    def test_journal_records_sequence_is_monotonic(self):
        execution_id = self.call("ps_start_execution", task=MARKETING_TASK)["execution_id"]
        self.discover(execution_id)
        self.call("ps_close", execution_id=execution_id)
        events = self.session.journal.read(execution_id=execution_id)
        seqs = [e["seq"] for e in events]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(events[0]["event"], "execution.started")
        self.assertEqual(events[-1]["event"], "execution.closed")


if __name__ == "__main__":
    unittest.main()
