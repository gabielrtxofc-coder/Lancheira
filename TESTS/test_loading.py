"""Dynamic loading: on-demand only, no category sweeps, no duplicates, traced."""

from __future__ import annotations

import unittest
from pathlib import Path

from support import (
    FIXTURE_SKILL,
    FIXTURE_WRITER,
    TempRepo,
    add_standard_catalog,
)

from personal_setup.errors import (
    RegistryError,
    ScopeViolationError,
    UnknownComponentError,
)
from personal_setup.loader import ComponentLoader, parse_sections
from personal_setup.registry import CapabilityRegistry


class LoadingCase(unittest.TestCase):
    def setUp(self):
        self.repo = TempRepo()
        add_standard_catalog(self.repo)
        self.registry = CapabilityRegistry.build(self.repo.root)
        self.loader = ComponentLoader(self.registry, self.repo.root)

    def tearDown(self):
        self.repo.cleanup()

    def runtime(self, **kwargs):
        return self.repo.runtime(**kwargs)

    def open_execution(self, runtime, task="fixture task"):
        execution = runtime.start_execution(task)
        return execution


class TestLoader(LoadingCase):
    def test_loads_one_component(self):
        loaded = self.loader.load(FIXTURE_WRITER)
        self.assertEqual(loaded.id, FIXTURE_WRITER)
        self.assertIn("Test instructions.", loaded.content)
        self.assertGreater(loaded.bytes_loaded, 20)

    def test_second_load_is_served_from_cache(self):
        first = self.loader.load(FIXTURE_WRITER)
        second = self.loader.load(FIXTURE_WRITER)
        self.assertIs(first, second)
        self.assertEqual(first.load_count, 2)
        reads = [e for e in self.loader.scan_events if e.get("action") == "read"]
        self.assertEqual(len(reads), 1)

    def test_unknown_component_is_refused(self):
        with self.assertRaises(UnknownComponentError):
            self.loader.load("skill.does.not.exist")

    def test_only_requested_files_are_read(self):
        self.loader.load(FIXTURE_WRITER)
        opened = [Path(p).name for p in self.loader.files_opened()]
        self.assertEqual(opened, ["writer.md"])

    def test_sections_are_parsed(self):
        loaded = self.loader.load(FIXTURE_WRITER)
        self.assertIn("Instructions", loaded.sections)
        self.assertIn("Test instructions.", loaded.sections["Instructions"])

    def test_parse_sections_handles_plain_body(self):
        sections = parse_sections("just text\nmore text")
        self.assertEqual(sections["(body)"], "just text\nmore text")

    def test_metadata_block_is_not_part_of_the_loaded_content(self):
        loaded = self.loader.load(FIXTURE_WRITER)
        self.assertNotIn("personal-setup:metadata", loaded.content)

    def test_unload_drops_the_cache_entry(self):
        self.loader.load(FIXTURE_WRITER)
        self.assertTrue(self.loader.unload(FIXTURE_WRITER))
        self.assertFalse(self.loader.unload(FIXTURE_WRITER))


class TestExecutionLoading(LoadingCase):
    def test_activation_loads_exactly_the_selected_components(self):
        runtime = self.runtime()
        execution = self.open_execution(runtime)
        execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(None, ids=[FIXTURE_WRITER])
        execution.activate([FIXTURE_WRITER])
        metrics = execution.metrics()
        filenames = sorted(Path(p).name for p in metrics["files_read_list"])
        # the writer and its required dependency; the optional tool is not loaded
        self.assertEqual(filenames, ["shared-skill.md", "writer.md"])
        self.assertIn(FIXTURE_SKILL, execution.active)
        execution.close()

    def test_no_files_are_read_during_discovery(self):
        runtime = self.runtime()
        execution = self.open_execution(runtime)
        found = execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(found)
        self.assertEqual(execution.metrics()["files_read"], 0)
        execution.close()

    def test_loading_a_category_is_not_possible(self):
        """There is no API that takes a category; only explicit ids."""
        runtime = self.runtime()
        execution = self.open_execution(runtime)
        execution.discover()
        with self.assertRaises(Exception):
            execution.activate(["test"])
        self.assertEqual(len(execution.active), 0)
        execution.close()

    def test_failed_activation_is_atomic(self):
        runtime = self.runtime()
        execution = self.open_execution(runtime)
        execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(None, ids=[FIXTURE_WRITER])
        # the second id does not exist, so the whole batch must be rejected
        with self.assertRaises(Exception):
            execution.activate([FIXTURE_WRITER, "agent.test.ghost"])
        self.assertEqual(sorted(execution.active), [])
        self.assertEqual(execution.metrics()["files_read"], 0)
        execution.close()

    def test_missing_permission_blocks_component_without_reading_files(self):
        runtime = self.runtime(
            permissions=["component:read", "component:activate", "execution:manage", "task:intent"]
        )
        execution = self.open_execution(runtime)
        execution.discover(explicit={"capabilities": ["building-capability"]})
        # Selection refuses the builder (it grants filesystem:write, which this
        # execution does not hold), so activation never reaches the disk.
        selection = execution.select(None, ids=["agent.test.builder"])
        self.assertEqual(selection.selected, [])
        rejected = {r["id"]: r for r in selection.rejected}
        self.assertEqual(rejected["agent.test.builder"]["reason"], "missing_permissions")
        with self.assertRaises(Exception):
            execution.activate(["agent.test.builder"])
        self.assertEqual(execution.active, {})
        self.assertEqual(execution.metrics()["files_read"], 0)
        execution.close()


class TestSelectionIsTheActivationGate(LoadingCase):
    """The runtime, not the caller, decides what may be activated."""

    def test_activation_without_any_discovery_is_refused(self):
        runtime = self.runtime()
        execution = self.open_execution(runtime)
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")
        self.assertEqual(execution.active, {})
        self.assertEqual(execution.metrics()["files_read"], 0)
        execution.close()

    def test_drifted_file_blocks_activation(self):
        with TempRepo() as repo:
            path = repo.add_component(cid="skill.test.drift2", ctype="skill", category="test")
            runtime = repo.runtime()
            runtime.registry  # build index
            path.write_text(path.read_text() + "\n<!-- later edit -->\n", encoding="utf-8")
            execution = runtime.start_execution("test drift")
            execution.discover(explicit={"capabilities": ["test-capability"]})
            execution.select(None, ids=["skill.test.drift2"])
            with self.assertRaises(RegistryError):
                execution.activate(["skill.test.drift2"])
            execution.close()

    def test_activated_component_is_traced_in_journal(self):
        runtime = self.runtime()
        execution = self.open_execution(runtime)
        found = execution.discover(explicit={"capabilities": ["writing-capability"]})
        selection = execution.select(found)
        execution.activate([s["id"] for s in selection.selected])
        events = runtime.journal.read(execution_id=execution.execution_id)
        names = [e["event"] for e in events]
        self.assertIn("components.activated", names)
        activated = [e for e in events if e["event"] == "components.activated"][0]
        self.assertEqual(sorted(activated["requested"]), sorted([s["id"] for s in selection.selected]))
        execution.read(selection.selected[0]["id"])
        names_after_read = [e["event"] for e in runtime.journal.read(execution_id=execution.execution_id)]
        self.assertIn("component.read", names_after_read)
        execution.close()

    def test_import_and_unload_are_traced(self):
        runtime = self.runtime()
        execution = self.open_execution(runtime)
        execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(None, ids=[FIXTURE_WRITER])
        execution.activate([FIXTURE_WRITER])
        token = execution.import_resource(FIXTURE_WRITER)["token"]
        again = execution.import_resource(FIXTURE_WRITER)
        self.assertTrue(again["reused"])
        execution.unload(token)
        events = [e["event"] for e in runtime.journal.read(execution_id=execution.execution_id)]
        self.assertIn("component.imported", events)
        self.assertIn("component.unloaded", events)
        execution.close()


if __name__ == "__main__":
    unittest.main()
