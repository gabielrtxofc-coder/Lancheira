"""Journal and operation recording: append-only, ordered, secret-free."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from support import REPO_ROOT  # noqa: F401 - sets sys.path for the runtime

from personal_setup.journal import MAX_FIELD_LEN, Journal, redact, sanitize


class TestRedaction(unittest.TestCase):
    def test_common_secret_shapes_are_redacted(self):
        cases = [
            "sk-" + "a" * 24,
            "password: hunter2",
            "api_key=abc123",
            "AKIA" + "1234567890ABCDEF",
            "ghp_" + "a" * 24,
            "eyJhbGciOi.eyJzdWIiOi.SflKxwRJSM",
        ]
        for secret in cases:
            with self.subTest(secret=secret):
                self.assertIn("REDACTED", redact(f"before {secret} after"))

    def test_plain_text_survives(self):
        text = "Desenvolva uma campanha para o produto digital"
        self.assertEqual(redact(text), text)

    def test_control_characters_are_stripped(self):
        cleaned = sanitize("a\x00b\x07c")
        self.assertEqual(cleaned, "abc")

    def test_long_values_are_truncated(self):
        cleaned = sanitize("x" * 5000)
        self.assertLessEqual(len(cleaned), MAX_FIELD_LEN + len("…[truncated]"))

    def test_nested_structures_are_sanitized(self):
        payload = {"outer": ["sk-" + "b" * 24, {"inner": "password: x"}]}
        cleaned = sanitize(payload)
        self.assertIn("REDACTED", json.dumps(cleaned))
        self.assertNotIn("password: x", json.dumps(cleaned))


class TestJournal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-journal-test-")
        self.path = Path(self.tmp.name) / "journal.jsonl"
        self.journal = Journal(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_only_and_ordered(self):
        for i in range(5):
            self.journal.write("test.event", "exec.1", index=i)
        lines = self.path.read_text().splitlines()
        self.assertEqual(len(lines), 5)
        seqs = [json.loads(line)["seq"] for line in lines]
        self.assertEqual(seqs, [1, 2, 3, 4, 5])

    def test_sequence_continues_across_instances(self):
        self.journal.write("a", "exec.1")
        second = Journal(self.path)
        record = second.write("b", "exec.1")
        self.assertEqual(record["seq"], 2)

    def test_filtering_by_execution_and_event(self):
        self.journal.write("a", "exec.1")
        self.journal.write("b", "exec.2")
        self.journal.write("a", "exec.2", note="x")
        self.assertEqual(len(self.journal.read(execution_id="exec.2")), 2)
        self.assertEqual(len(self.journal.read(events=["a"])), 2)
        self.assertEqual(len(self.journal.read(execution_id="exec.2", events=["a"])), 1)

    def test_records_are_sanitized_on_write(self):
        self.journal.write("test", "exec.1", note="password: letmein", argv=["sk-" + "c" * 24])
        raw = self.path.read_text()
        self.assertNotIn("letmein", raw)
        self.assertNotIn("c" * 24, raw)

    def test_corrupt_lines_are_reported_not_fatal(self):
        self.journal.write("good", "exec.1")
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write("{not json\n")
        records = self.journal.read()
        self.assertEqual(records[0]["event"], "good")
        self.assertEqual(records[-1]["event"], "journal.corrupt_line")

    def test_stats(self):
        self.journal.write("a", "exec.1")
        self.journal.write("a", "exec.1")
        self.journal.write("b", "exec.1")
        stats = self.journal.stats("exec.1")
        self.assertEqual(stats["records"], 3)
        self.assertEqual(stats["by_event"], {"a": 2, "b": 1})


class TestExecutionJournaling(unittest.TestCase):
    def test_lifecycle_events_are_recorded_in_order(self):
        from support import REPO_ROOT
        from personal_setup.session import PersonalSetupSession

        with tempfile.TemporaryDirectory() as tmp:
            session = PersonalSetupSession(REPO_ROOT, journal_root=tmp)
            execution = session.start_execution("campanha de anúncios")
            execution.discover()
            selection = execution.select(execution.discover().candidates)
            execution.activate([s["id"] for s in selection.selected])
            execution.read(selection.selected[0]["id"])
            execution.close()

            events = [e["event"] for e in session.journal.read(execution_id=execution.execution_id)]
            ordered = [
                "execution.started",
                "task.discovered",
                "task.selected",
                "components.activated",
                "component.read",
                "execution.closed",
            ]
            positions = [events.index(name) for name in ordered]
            self.assertEqual(positions, sorted(positions))

    def test_every_activation_carries_a_receipt(self):
        from support import REPO_ROOT
        from personal_setup.session import PersonalSetupSession

        with tempfile.TemporaryDirectory() as tmp:
            session = PersonalSetupSession(REPO_ROOT, journal_root=tmp)
            execution = session.start_execution("campanha de anúncios")
            execution.discover()
            selection = execution.select(execution.discover().candidates)
            execution.activate([s["id"] for s in selection.selected])
            for component_id in execution.active:
                self.assertTrue(session.has_receipt(component_id), component_id)
            events = [e["event"] for e in session.journal.read(execution_id=execution.execution_id)]
            self.assertEqual(events.count("receipt.issued"), len(execution.active))


if __name__ == "__main__":
    unittest.main()
