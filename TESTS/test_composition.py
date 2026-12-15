"""Composition of capabilities across specialties, and duplicate prevention.

Runs entirely on the fixture catalog (``*.test.*`` namespace).
"""

from __future__ import annotations

import unittest

from support import (
    FIXTURE_BUILDER,
    FIXTURE_SKILL,
    FIXTURE_WRITER,
    TempRepo,
    add_standard_catalog,
    permission_list,
)

COMPOSITION_TASK = "Crie a peça de lançamento: escreva o texto e construa o formulário."


class CompositionCase(unittest.TestCase):
    def setUp(self):
        self.repo = TempRepo()
        add_standard_catalog(self.repo)

    def tearDown(self):
        self.repo.cleanup()

    def runtime(self, **kwargs):
        kwargs.setdefault("permissions", permission_list())
        return self.repo.runtime(**kwargs)


class TestComposition(CompositionCase):
    def test_two_specialties_in_one_scope(self):
        runtime = self.runtime()
        execution = runtime.start_execution(COMPOSITION_TASK)
        found = execution.discover(
            limit=20, explicit={"capabilities": ["writing-capability", "building-capability"]}
        )
        ids = [c.id for c in found.candidates]
        self.assertIn(FIXTURE_WRITER, ids)
        self.assertIn(FIXTURE_BUILDER, ids)

        selection = execution.select(found.candidates, ids=[FIXTURE_WRITER, FIXTURE_BUILDER])
        self.assertEqual(len(selection.selected), 2)

        execution.activate([s["id"] for s in selection.selected])
        active = set(execution.active)
        self.assertIn(FIXTURE_WRITER, active)
        self.assertIn(FIXTURE_BUILDER, active)
        # the shared dependency appears exactly once
        self.assertEqual(list(execution.active).count(FIXTURE_SKILL), 1)

        writer = execution.read(FIXTURE_WRITER)["content"]
        builder = execution.read(FIXTURE_BUILDER)["content"]
        self.assertNotEqual(writer, builder)
        execution.close()

    def test_composition_does_not_create_registry_entries(self):
        runtime = self.runtime()
        before = len(runtime.registry), runtime.registry.ids()
        execution = runtime.start_execution(COMPOSITION_TASK)
        found = execution.discover(
            limit=20, explicit={"capabilities": ["writing-capability", "building-capability"]}
        )
        execution.select(found.candidates, ids=[FIXTURE_WRITER, FIXTURE_BUILDER])
        execution.activate([FIXTURE_WRITER, FIXTURE_BUILDER])
        execution.close()
        after = len(runtime.registry), runtime.registry.ids()
        self.assertEqual(before, after)

    def test_each_component_keeps_its_declared_permissions(self):
        runtime = self.runtime()
        execution = runtime.start_execution(COMPOSITION_TASK)
        execution.discover(explicit={"capabilities": ["writing-capability", "building-capability"]})
        execution.select(None, ids=[FIXTURE_WRITER, FIXTURE_BUILDER])
        execution.activate([FIXTURE_WRITER, FIXTURE_BUILDER])
        facts = {cid: runtime.registry.get(cid)["permissions"]["grants"] for cid in execution.active}
        self.assertIn("filesystem:write", facts[FIXTURE_BUILDER])
        self.assertIn("component:activate", facts[FIXTURE_WRITER])
        # a component never inherits another component's permissions
        self.assertNotIn("filesystem:write", facts[FIXTURE_WRITER])
        execution.close()

    def test_scope_does_not_leak_between_concurrent_executions(self):
        runtime = self.runtime()
        writer_exec = runtime.start_execution(COMPOSITION_TASK)
        builder_exec = runtime.start_execution(COMPOSITION_TASK)
        writer_exec.discover(explicit={"capabilities": ["writing-capability"]})
        writer_exec.select(None, ids=[FIXTURE_WRITER])
        builder_exec.discover(explicit={"capabilities": ["building-capability"]})
        builder_exec.select(None, ids=[FIXTURE_BUILDER])
        writer_exec.activate([FIXTURE_WRITER])
        builder_exec.activate([FIXTURE_BUILDER])
        self.assertNotIn(FIXTURE_BUILDER, writer_exec.active)
        self.assertNotIn(FIXTURE_WRITER, builder_exec.active)
        with self.assertRaises(Exception):
            writer_exec.read(FIXTURE_BUILDER)
        writer_exec.close()
        builder_exec.close()


class TestDuplicatePrevention(CompositionCase):
    def test_repeated_activation_is_idempotent(self):
        runtime = self.runtime()
        execution = runtime.start_execution(COMPOSITION_TASK)
        execution.discover()
        execution.select(None, ids=[FIXTURE_WRITER])
        first = execution.activate([FIXTURE_WRITER])
        loaded_first = sorted(execution.active)
        second = execution.activate([FIXTURE_WRITER])
        self.assertEqual(sorted(execution.active), loaded_first)
        self.assertEqual(second["activated"], [])
        self.assertGreaterEqual(second["duplicates_prevented"], 1)
        execution.close()

    def test_duplicate_ids_in_one_request_are_collapsed(self):
        runtime = self.runtime()
        execution = runtime.start_execution(COMPOSITION_TASK)
        execution.discover()
        execution.select(None, ids=[FIXTURE_WRITER])
        summary = execution.activate([FIXTURE_WRITER, FIXTURE_WRITER])
        self.assertEqual(summary["requested"], [FIXTURE_WRITER])
        self.assertGreaterEqual(summary["duplicates_prevented"], 1)
        execution.close()

    def test_component_loaded_once_across_two_activations(self):
        runtime = self.runtime()
        execution = runtime.start_execution(COMPOSITION_TASK)
        execution.discover(explicit={"capabilities": ["writing-capability", "building-capability"]})
        execution.select(None, ids=[FIXTURE_WRITER, FIXTURE_BUILDER])
        execution.activate([FIXTURE_WRITER])
        execution.activate([FIXTURE_BUILDER])
        files = execution.metrics()["files_read_list"]
        self.assertEqual(len(files), len(set(files)))
        self.assertEqual(files.count(files[0]), 1)
        # the shared skill file is opened once even though both agents need it
        self.assertEqual(len([f for f in files if "shared-skill" in f]), 1)
        execution.close()

    def test_journal_does_not_record_duplicate_activation_events(self):
        runtime = self.runtime()
        execution = runtime.start_execution(COMPOSITION_TASK)
        execution.discover()
        execution.select(None, ids=[FIXTURE_WRITER])
        execution.activate([FIXTURE_WRITER])
        execution.activate([FIXTURE_WRITER])
        events = [
            e for e in runtime.journal.read(execution_id=execution.execution_id)
            if e["event"] == "receipt.issued"
        ]
        self.assertEqual(len(events), len(execution.active))
        execution.close()


if __name__ == "__main__":
    unittest.main()
