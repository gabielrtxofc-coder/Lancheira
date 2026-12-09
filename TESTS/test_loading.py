"""Dynamic loading: on-demand only, no category sweeps, no duplicates, traced."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from support import REPO_ROOT, RealRepoSession, TempRepo

from personal_setup.errors import (
    RegistryError,
    ScopeViolationError,
    UnknownComponentError,
)
from personal_setup.loader import ComponentLoader, parse_sections
from personal_setup.registry import CapabilityRegistry

MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."
ENGINEERING_TASK = "Analise e corrija um erro de código no módulo de pagamento."


class TestLoader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = CapabilityRegistry.build(REPO_ROOT)

    def setUp(self):
        self.loader = ComponentLoader(self.registry, REPO_ROOT)

    def test_loads_one_component(self):
        loaded = self.loader.load("skill.marketing.direct-response-copywriting")
        self.assertEqual(loaded.id, "skill.marketing.direct-response-copywriting")
        self.assertIn("five-part structure", loaded.content)
        self.assertGreater(loaded.bytes_loaded, 100)

    def test_second_load_is_served_from_cache(self):
        first = self.loader.load("agent.marketing.copywriter")
        second = self.loader.load("agent.marketing.copywriter")
        self.assertIs(first, second)
        self.assertEqual(first.load_count, 2)
        reads = [e for e in self.loader.scan_events if e.get("action") == "read"]
        self.assertEqual(len(reads), 1)

    def test_unknown_component_is_refused(self):
        with self.assertRaises(UnknownComponentError):
            self.loader.load("skill.does.not.exist")

    def test_only_requested_files_are_read(self):
        self.loader.load("agent.marketing.copywriter")
        opened = [Path(p).name for p in self.loader.files_opened()]
        self.assertEqual(opened, ["copywriter.md"])

    def test_sections_are_parsed(self):
        loaded = self.loader.load("agent.engineering.debugger")
        self.assertIn("Instructions", loaded.sections)
        self.assertIn("Output contract", loaded.sections)
        self.assertIn("root cause", loaded.sections["Instructions"].lower())

    def test_parse_sections_handles_plain_body(self):
        sections = parse_sections("just text\nmore text")
        self.assertEqual(sections["(body)"], "just text\nmore text")

    def test_metadata_block_is_not_part_of_the_loaded_content(self):
        loaded = self.loader.load("rule.global.context-economy")
        self.assertNotIn("personal-setup:metadata", loaded.content)

    def test_unload_drops_the_cache_entry(self):
        self.loader.load("rule.global.context-economy")
        self.assertTrue(self.loader.unload("rule.global.context-economy"))
        self.assertFalse(self.loader.unload("rule.global.context-economy"))


class TestExecutionLoading(unittest.TestCase):
    def test_activation_loads_exactly_the_selected_components(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            found = execution.discover()
            selection = execution.select(found.candidates)
            selected = [s["id"] for s in selection.selected]
            execution.activate(selected)
            metrics = execution.metrics()
            filenames = sorted(Path(p).name for p in metrics["files_read_list"])
            expected = sorted(
                s["path"].split("/")[-1] for s in (session.registry.get(i) for i in execution.active)
            )
            self.assertEqual(filenames, expected)
            execution.close()

    def test_no_files_are_read_during_discovery(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            execution.discover()
            execution.select(execution.discover().candidates)
            self.assertEqual(execution.metrics()["files_read"], 0)
            execution.close()

    def test_loading_a_category_is_not_possible(self):
        """There is no API that takes a category; only explicit ids."""
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            execution.discover()
            with self.assertRaises(Exception):
                execution.activate(["marketing"])
            self.assertEqual(len(execution.active), 0)
            execution.close()

    def test_failed_activation_is_atomic(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            execution.discover()
            # the second id does not exist, so the whole batch must be rejected
            with self.assertRaises(Exception):
                execution.activate(["agent.marketing.copywriter", "agent.ghost.component"])
            self.assertEqual(sorted(execution.active), [])
            self.assertEqual(execution.metrics()["files_read"], 0)
            execution.close()

    def test_missing_permission_blocks_activation_without_reading_files(self):
        with RealRepoSession(
            permissions=["component:read", "component:activate", "execution:manage", "task:intent"]
        ) as session:
            execution = session.start_execution(ENGINEERING_TASK)
            execution.discover()
            # Selection proposes it; activation must still refuse, without I/O.
            execution.select(None, ids=["agent.engineering.developer"])
            with self.assertRaises(Exception):
                execution.activate(["agent.engineering.developer"])
            self.assertEqual(execution.active, {})
            self.assertEqual(execution.metrics()["files_read"], 0)
            execution.close()


class TestSelectionIsTheActivationGate(unittest.TestCase):
    """The runtime, not the caller, decides what may be activated."""

    def test_activation_without_any_discovery_is_refused(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            with self.assertRaises(ScopeViolationError) as ctx:
                execution.activate(["agent.marketing.copywriter"])
            self.assertEqual(
                ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY"
            )
            self.assertEqual(execution.active, {})
            self.assertEqual(execution.metrics()["files_read"], 0)
            execution.close()

    def test_drifted_file_blocks_activation(self):
        with TempRepo() as repo:
            path = repo.add_component(cid="skill.test.drift2", ctype="skill", category="test")
            session = repo.session()
            session.registry  # build index
            path.write_text(path.read_text() + "\n<!-- later edit -->\n", encoding="utf-8")
            execution = session.start_execution("test drift")
            execution.discover(explicit={"capabilities": ["test-capability"]})
            execution.select(None, ids=["skill.test.drift2"])
            with self.assertRaises(RegistryError):
                execution.activate(["skill.test.drift2"])
            execution.close()

    def test_activated_component_is_traced_in_journal(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            found = execution.discover()
            selection = execution.select(found.candidates)
            execution.activate([s["id"] for s in selection.selected])
            events = session.journal.read(execution_id=execution.execution_id)
            names = [e["event"] for e in events]
            self.assertIn("components.activated", names)
            activated = [e for e in events if e["event"] == "components.activated"][0]
            self.assertEqual(sorted(activated["requested"]), sorted([s["id"] for s in selection.selected]))
            execution.read(selection.selected[0]["id"])
            names_after_read = [
                e["event"]
                for e in session.journal.read(execution_id=execution.execution_id)
            ]
            self.assertIn("component.read", names_after_read)
            execution.close()

    def test_import_and_unload_are_traced(self):
        with RealRepoSession() as session:
            execution = session.start_execution(MARKETING_TASK)
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            execution.activate(["agent.marketing.copywriter"])
            token = execution.import_resource("agent.marketing.copywriter")["token"]
            again = execution.import_resource("agent.marketing.copywriter")
            self.assertTrue(again["reused"])
            execution.unload(token)
            events = [e["event"] for e in session.journal.read(execution_id=execution.execution_id)]
            self.assertIn("component.imported", events)
            self.assertIn("component.unloaded", events)
            execution.close()


if __name__ == "__main__":
    unittest.main()
