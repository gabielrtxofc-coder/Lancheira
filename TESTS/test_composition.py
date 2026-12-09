"""Composition of capabilities across specialties, and duplicate prevention."""

from __future__ import annotations

import unittest

from support import REPO_ROOT, RealRepoSession, permission_list

COMPOSITION_TASK = (
    "Crie a landing page de lançamento: copy de anúncio para o público do produto "
    "e aprove o código do formulário de captura."
)


class TestComposition(unittest.TestCase):
    def test_two_specialties_in_one_scope(self):
        with RealRepoSession(permissions=permission_list()) as session:
            execution = session.start_execution(COMPOSITION_TASK)
            found = execution.discover(limit=20)
            ids = [c.id for c in found.candidates]
            self.assertTrue(any(".marketing." in i for i in ids))
            self.assertTrue(any(".engineering." in i for i in ids))

            selection = execution.select(
                found.candidates,
                ids=["agent.marketing.copywriter", "agent.engineering.developer"],
            )
            self.assertEqual(len(selection.selected), 2)

            execution.activate([s["id"] for s in selection.selected])
            active = set(execution.active)
            self.assertIn("agent.marketing.copywriter", active)
            self.assertIn("agent.engineering.developer", active)
            # the shared global rule appears exactly once
            self.assertEqual(list(execution.active).count("rule.global.context-economy"), 1)

            marketing = execution.read("agent.marketing.copywriter")["content"]
            engineering = execution.read("agent.engineering.developer")["content"]
            self.assertNotEqual(marketing, engineering)
            execution.close()

    def test_composition_does_not_create_registry_entries(self):
        with RealRepoSession(permissions=permission_list()) as session:
            before = len(session.registry), session.registry.ids()
            execution = session.start_execution(COMPOSITION_TASK)
            found = execution.discover(limit=20)
            execution.select(
                found.candidates,
                ids=["agent.marketing.copywriter", "agent.engineering.developer"],
            )
            execution.activate(["agent.marketing.copywriter", "agent.engineering.developer"])
            execution.close()
            after = len(session.registry), session.registry.ids()
            self.assertEqual(before, after)

    def test_each_component_keeps_its_declared_permissions(self):
        with RealRepoSession(permissions=permission_list()) as session:
            execution = session.start_execution(COMPOSITION_TASK)
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter", "agent.engineering.developer"])
            execution.activate(["agent.marketing.copywriter", "agent.engineering.developer"])
            facts = {
                cid: session.registry.get(cid)["permissions"]["grants"] for cid in execution.active
            }
            self.assertIn("filesystem:write", facts["agent.engineering.developer"])
            self.assertIn("component:activate", facts["agent.marketing.copywriter"])
            # a component never inherits another component's permissions
            self.assertNotIn("filesystem:write", facts["agent.marketing.copywriter"])
            execution.close()

    def test_scope_does_not_leak_between_concurrent_executions(self):
        with RealRepoSession(permissions=permission_list()) as session:
            marketing = session.start_execution(COMPOSITION_TASK)
            engineering = session.start_execution(COMPOSITION_TASK)
            marketing.discover()
            marketing.select(None, ids=["agent.marketing.copywriter"])
            engineering.discover()
            engineering.select(None, ids=["agent.engineering.developer"])
            marketing.activate(["agent.marketing.copywriter"])
            engineering.activate(["agent.engineering.developer"])
            self.assertNotIn("agent.engineering.developer", marketing.active)
            self.assertNotIn("agent.marketing.copywriter", engineering.active)
            with self.assertRaises(Exception):
                marketing.read("agent.engineering.developer")
            marketing.close()
            engineering.close()


class TestDuplicatePrevention(unittest.TestCase):
    def test_repeated_activation_is_idempotent(self):
        with RealRepoSession(permissions=permission_list()) as session:
            execution = session.start_execution("campanha de anúncios")
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            first = execution.activate(["agent.marketing.copywriter"])
            loaded_first = sorted(execution.active)
            second = execution.activate(["agent.marketing.copywriter"])
            self.assertEqual(sorted(execution.active), loaded_first)
            self.assertEqual(second["activated"], [])
            self.assertGreaterEqual(second["duplicates_prevented"], 1)
            execution.close()

    def test_duplicate_ids_in_one_request_are_collapsed(self):
        with RealRepoSession(permissions=permission_list()) as session:
            execution = session.start_execution("campanha de anúncios")
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            summary = execution.activate(
                ["agent.marketing.copywriter", "agent.marketing.copywriter"]
            )
            self.assertEqual(summary["requested"], ["agent.marketing.copywriter"])
            self.assertGreaterEqual(summary["duplicates_prevented"], 1)
            execution.close()

    def test_component_loaded_once_across_two_activations(self):
        with RealRepoSession(permissions=permission_list()) as session:
            execution = session.start_execution("corrija um erro de código")
            execution.discover()
            execution.select(None, ids=["agent.engineering.debugger", "agent.engineering.developer"])
            execution.activate(["agent.engineering.debugger"])
            execution.activate(["agent.engineering.developer"])
            files = execution.metrics()["files_read_list"]
            self.assertEqual(len(files), len(set(files)))
            self.assertEqual(files.count(files[0]), 1)
            self.assertEqual(
                len([f for f in files if "context-economy" in f]), 1
            )
            execution.close()

    def test_journal_does_not_record_duplicate_activation_events(self):
        with RealRepoSession(permissions=permission_list()) as session:
            execution = session.start_execution("campanha de anúncios")
            execution.discover()
            execution.select(None, ids=["agent.marketing.copywriter"])
            execution.activate(["agent.marketing.copywriter"])
            execution.activate(["agent.marketing.copywriter"])
            events = [
                e for e in session.journal.read(execution_id=execution.execution_id)
                if e["event"] == "receipt.issued"
            ]
            self.assertEqual(len(events), len(execution.active))
            execution.close()


if __name__ == "__main__":
    unittest.main()
