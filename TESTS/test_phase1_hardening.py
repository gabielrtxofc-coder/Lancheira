"""Adversarial tests for the runtime hardening pass.

Every test here exists because a *reproduction* failed before the fix.  They are
grouped by defect, and each group starts with the attack rather than with the
expected behaviour:

  H1  activation without selection (the isolation bypass)
  H2  execution lifecycle and revocation (the scope that ends and stays ended)
  H4  path containment of registry entries
  H5  journal integrity and retroactive edits
  H6  concurrency of the activation gate
  H7  the CLI host's own authority

H3 (the MCP facade as a hostile-input boundary) left with the facade itself
(ADR-014): the enforcement boundary is the Execution, and these tests attack the
library API directly.  Generic mechanism tests run against a fixture catalog
(``*.test.*`` ids); the H4/H7 groups touch the official catalog because they
validate the shipped repository and CLI.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from support import (
    FIXTURE_BUILDER,
    FIXTURE_SKILL,
    FIXTURE_WRITER,
    REPO_ROOT,
    TempRepo,
    add_standard_catalog,
    permission_list,
)

from personal_setup.errors import (
    ExecutionClosedError,
    PersonalSetupError,
    RegistryError,
    ScopeViolationError,
)
from personal_setup.execution import start_execution
from personal_setup.journal import Journal
from personal_setup.policy import HostPolicy
from personal_setup.registry import CapabilityRegistry
from personal_setup.runtime import PersonalSetupRuntime

MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."
ENGINEERING_TASK = "Analise e corrija um erro de código no módulo de pagamento."
COPYWRITER = "agent.marketing.copywriter"
SOFTWARE_ENGINEER = "agent.engineering.software-engineer"


class FixtureCase(unittest.TestCase):
    """A fixture catalog plus a restrictive runtime (fail-safe defaults)."""

    def setUp(self):
        self.repo = TempRepo()
        add_standard_catalog(self.repo)
        self.runtime = PersonalSetupRuntime(
            self.repo.root,
            policy=HostPolicy.restrictive(),
            journal_root=self.repo.journal_dir,
        )

    def tearDown(self):
        self.repo.cleanup()

    def open_fixture_execution(self, **kwargs):
        return self.runtime.start_execution("fixture hardening task", **kwargs)


# ---------------------------------------------------------------------------
# H1 — activation without selection
# ---------------------------------------------------------------------------


class TestActivationRequiresSelection(FixtureCase):
    """The gate lives in Execution, so it applies to *every* caller."""

    def test_library_activate_without_discovery_is_refused(self):
        """The original defect: 3 components activated with zero discovery."""
        execution = self.open_fixture_execution()
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")
        self.assertEqual(execution.active, {})
        self.assertEqual(execution.metrics()["files_read"], 0)
        # And the instructions never became readable.
        with self.assertRaises(ScopeViolationError):
            execution.read(FIXTURE_WRITER)
        execution.close()

    def test_discovery_alone_does_not_authorise_activation(self):
        """Discovery *presents*; only selection *chooses*."""
        execution = self.open_fixture_execution()
        found = execution.discover(explicit={"capabilities": ["test-capability"]})
        presented = {c.id for c in found.candidates}
        self.assertIn(FIXTURE_WRITER, presented)
        # The execution records who presented it, and refuses to activate it.
        self.assertIn(FIXTURE_WRITER, execution.discovered_components)
        self.assertNotIn(FIXTURE_WRITER, execution.selected_components)
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        self.assertEqual(
            ctx.exception.details["presented_but_not_selected"], [FIXTURE_WRITER]
        )
        execution.close()

    def test_code_distinguishes_never_presented_from_not_selected(self):
        """The two refusals mean different things and must not be conflated."""
        execution = self.runtime.start_execution("escrever um texto")
        # Only the writer is presented; the builder exists but is never discovered.
        execution.discover(explicit={"capabilities": ["writing-capability"]})
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([FIXTURE_BUILDER])
        self.assertEqual(ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")
        self.assertEqual(
            ctx.exception.details["never_discovered"], [FIXTURE_BUILDER]
        )
        execution.close()

    def test_a_component_rejected_by_selection_cannot_be_activated(self):
        """Reproduced defect: rejected-for-missing-permission, then activated."""
        runtime = PersonalSetupRuntime(
            self.repo.root,
            permissions=["component:read", "component:activate", "execution:manage", "task:intent"],
            journal_root=self.repo.journal_dir,
        )
        execution = runtime.start_execution("fixture hardening task")
        found = execution.discover(explicit={"capabilities": ["building-capability"]})
        selection = execution.select(found, ids=[FIXTURE_BUILDER])
        self.assertEqual(selection.selected, [])
        self.assertEqual(selection.rejected[0]["reason"], "missing_permissions")
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([FIXTURE_BUILDER])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        self.assertEqual(execution.active, {})
        execution.close()

    def test_selection_is_not_reusable_after_deactivation(self):
        """Revoking a component must not leave a standing authorisation."""
        runtime = self.repo.runtime(permissions=permission_list())
        execution = runtime.start_execution("fixture hardening task")
        found = execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(found, ids=[FIXTURE_WRITER])
        execution.activate([FIXTURE_WRITER])
        execution.deactivate(FIXTURE_WRITER)
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        execution.close()

    def test_the_gate_cannot_be_disabled_by_an_argument(self):
        """No keyword argument exists that widens the authorisation set."""
        execution = self.open_fixture_execution()
        with self.assertRaises(TypeError):
            execution.activate([FIXTURE_WRITER], allow_unselected=True)  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            execution.activate([FIXTURE_WRITER], skip_receipt=True)  # type: ignore[call-arg]
        self.assertEqual(execution.active, {})
        execution.close()

    def test_no_environment_waiver_re_opens_the_gate(self):
        """ADR-009 removed the waiver env var; it must stay removed."""
        for name in (
            "PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION",
            "PERSONAL_SETUP_ALLOW_UNSELECTED_ACTIVATION",
            "PERSONAL_SETUP_INSECURE",
        ):
            os.environ[name] = "1"
        try:
            execution = self.open_fixture_execution()
            with self.assertRaises(ScopeViolationError):
                execution.activate([FIXTURE_WRITER])
            self.assertEqual(execution.active, {})
            execution.close()
        finally:
            for name in (
                "PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION",
                "PERSONAL_SETUP_ALLOW_UNSELECTED_ACTIVATION",
                "PERSONAL_SETUP_INSECURE",
            ):
                os.environ.pop(name, None)

    def test_dependencies_load_only_through_an_authorised_parent(self):
        """The resolver widens the scope; the caller cannot."""
        execution = self.open_fixture_execution()
        found = execution.discover(
            explicit={"capabilities": ["writing-capability", "shared-fixture-capability"]}
        )
        execution.select(found, ids=[FIXTURE_WRITER])
        summary = execution.activate([FIXTURE_WRITER])
        self.assertIn(FIXTURE_SKILL, summary["activated"])
        # ... but the dependency itself was never selectable on its own.
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([FIXTURE_SKILL])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        execution.close()

    def test_attack_does_not_poison_the_execution(self):
        """A refused activation leaves the execution usable and audited."""
        execution = self.open_fixture_execution()
        found = execution.discover(explicit={"capabilities": ["test-capability"]})
        execution.select(found, ids=[FIXTURE_WRITER])
        for _ in range(3):
            with self.assertRaises(ScopeViolationError):
                execution.activate([FIXTURE_BUILDER])
        self.assertEqual(execution.counters["denied_operations"], 3)
        execution.activate([FIXTURE_WRITER])
        self.assertIn("Test instructions.", execution.read(FIXTURE_WRITER)["content"])
        execution.close()


# ---------------------------------------------------------------------------
# H2 — execution lifecycle and revocation
# ---------------------------------------------------------------------------


class TestExecutionLifecycleAndRevocation(FixtureCase):
    """The unit of work is the execution: when it ends, everything it held goes.

    (The old H2 tested conversational *session* lifecycle; that responsibility
    left the product — see ADR-014.  What remains, and is enforced here, is the
    execution scope: closing it revokes receipts and refuses every operation.)
    """

    def test_close_revokes_active_components_and_receipts(self):
        execution = self.open_fixture_execution()
        found = execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(found, ids=[FIXTURE_WRITER])
        execution.activate([FIXTURE_WRITER])
        self.assertTrue(execution.active)
        summary = execution.close(reason="test")
        self.assertTrue(summary["closed"])
        self.assertEqual(execution.active, {})
        self.assertGreaterEqual(summary["receipts_revoked"], 1)
        self.assertEqual(self.runtime.receipts.stats()["claimed"], 0)

    def test_every_operation_after_close_is_refused(self):
        execution = self.open_fixture_execution()
        execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(None, ids=[FIXTURE_WRITER])
        execution.activate([FIXTURE_WRITER])
        execution.close(reason="test")
        for call in (
            lambda: execution.discover(),
            lambda: execution.select(None, ids=[FIXTURE_WRITER]),
            lambda: execution.activate([FIXTURE_WRITER]),
            lambda: execution.read(FIXTURE_WRITER),
            lambda: execution.import_resource(FIXTURE_WRITER),
            lambda: execution.list_active(),
            lambda: execution.status(),
            lambda: execution.tool_manifest(),
            lambda: execution.call_tool("echo_tool", {"value": "x"}),
            lambda: execution.plan([FIXTURE_WRITER]),
        ):
            with self.assertRaises(ExecutionClosedError):
                call()

    def test_close_is_idempotent_and_journalled(self):
        execution = self.open_fixture_execution()
        first = execution.close(reason="first")
        second = execution.close(reason="second")
        self.assertTrue(first["closed"])
        self.assertTrue(second["already_closed"])
        events = [e["event"] for e in self.runtime.journal.read()]
        self.assertEqual(events.count("execution.closed"), 1)

    def test_closing_one_execution_keeps_the_others_working(self):
        """The runtime is not a conversation: closing one scope ends one scope."""
        first = self.open_fixture_execution()
        second = self.open_fixture_execution()
        first.discover(explicit={"capabilities": ["writing-capability"]})
        first.select(None, ids=[FIXTURE_WRITER])
        first.activate([FIXTURE_WRITER])
        first.close(reason="done")
        second.discover(explicit={"capabilities": ["writing-capability"]})
        second.select(None, ids=[FIXTURE_WRITER])
        second.activate([FIXTURE_WRITER])
        self.assertIn(FIXTURE_WRITER, second.active)
        second.close()

    def test_closed_execution_reports_itself_closed(self):
        execution = self.open_fixture_execution()
        self.assertFalse(execution.closed)
        execution.close(reason="test")
        self.assertTrue(execution.closed)


# ---------------------------------------------------------------------------
# H4 — path containment
# ---------------------------------------------------------------------------


class TestRegistryPathContainment(unittest.TestCase):
    """A tampered index must not be able to name a file outside the root."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-h4-")
        self.root = Path(self.tmp.name) / "repo"
        shutil.copytree(
            REPO_ROOT, self.root,
            ignore=shutil.ignore_patterns(".git", ".runtime", "__pycache__", "*.pyc"),
        )
        self.index = self.root / "REGISTRY" / "index.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _rewrite_path(self, component_id: str, new_path: str) -> None:
        data = json.loads(self.index.read_text(encoding="utf-8"))
        for component in data["components"]:
            if component["id"] == component_id:
                component["path"] = new_path
        self.index.write_text(json.dumps(data), encoding="utf-8")

    def _loader(self):
        registry = CapabilityRegistry.load(self.root)
        from personal_setup.loader import ComponentLoader

        return ComponentLoader(registry, self.root)

    def test_parent_relative_path_is_refused(self):
        secret = self.root.parent / "secret.md"
        secret.write_text("```personal-setup:metadata\nid: rule.global.context-economy\n```\n\n## x\nLEAK")
        self._rewrite_path(COPYWRITER, "../secret.md")
        with self.assertRaises(RegistryError) as ctx:
            self._loader().load(COPYWRITER)
        self.assertEqual(ctx.exception.details["detail_code"], "PATH_ESCAPES_ROOT")
        self.assertNotIn("LEAK", str(ctx.exception.details))

    def test_absolute_path_is_refused(self):
        self._rewrite_path(COPYWRITER, "/etc/passwd")
        with self.assertRaises(RegistryError) as ctx:
            self._loader().load(COPYWRITER)
        self.assertEqual(ctx.exception.details["detail_code"], "PATH_ESCAPES_ROOT")

    def test_symlink_that_escapes_is_refused(self):
        outside = self.root.parent / "outside.md"
        outside.write_text("```personal-setup:metadata\nid: rule.global.context-economy\n```\n\n## x\nLEAK")
        link = self.root / "AGENTS" / "marketing" / "linked.md"
        if link.exists():
            link.unlink()
        link.symlink_to(outside)
        self._rewrite_path(COPYWRITER, "AGENTS/marketing/linked.md")
        with self.assertRaises(RegistryError) as ctx:
            self._loader().load(COPYWRITER)
        self.assertEqual(ctx.exception.details["detail_code"], "PATH_ESCAPES_ROOT")

    def test_traversal_is_refused_before_any_read(self):
        """No component bytes are read when the path is refused."""
        secret = self.root.parent / "secret2.md"
        secret.write_text("```personal-setup:metadata\nid: rule.global.context-economy\n```\n")
        self._rewrite_path(COPYWRITER, "../secret2.md")
        loader = self._loader()
        try:
            loader.load(COPYWRITER)
        except RegistryError:
            pass
        self.assertEqual(loader.files_opened(), [])

    def test_legitimate_relative_path_still_loads(self):
        loader = self._loader()
        loaded = loader.load(COPYWRITER)
        self.assertTrue(loaded.content)
        self.assertEqual(
            loader.files_opened().count(str(self.root / "AGENTS/marketing/copywriter.md")), 1
        )


# ---------------------------------------------------------------------------
# H5 — journal integrity
# ---------------------------------------------------------------------------


class TestJournalIntegrity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-h5-")
        self.path = Path(self.tmp.name) / "j.jsonl"
        self.journal = Journal(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_seal_commits_to_every_record(self):
        for i in range(4):
            self.journal.write("gate.event", "exec.1", i=i)
        seal = self.journal.seal()
        self.assertEqual(seal["records"], 4)
        self.assertTrue(seal["chain"])

    def test_editing_an_old_record_changes_the_digest(self):
        for i in range(3):
            self.journal.write("gate.event", "exec.1", i=i)
        original = self.journal.seal()["chain"]
        lines = self.path.read_text(encoding="utf-8").splitlines()
        tampered = json.loads(lines[0])
        tampered["i"] = 99
        lines[0] = json.dumps(tampered, separators=(",", ":"))
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertNotEqual(Journal(self.path).digest()["chain"], original)

    def test_removing_a_record_changes_the_digest(self):
        for i in range(3):
            self.journal.write("gate.event", "exec.1", i=i)
        original = self.journal.seal()["chain"]
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.path.write_text("\n".join(lines[1:]) + "\n", encoding="utf-8")
        self.assertNotEqual(Journal(self.path).digest()["chain"], original)

    def test_reordering_records_changes_the_digest(self):
        for i in range(3):
            self.journal.write("gate.event", "exec.1", i=i)
        original = self.journal.seal()["chain"]
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.path.write_text("\n".join(reversed(lines)) + "\n", encoding="utf-8")
        self.assertNotEqual(Journal(self.path).digest()["chain"], original)

    def test_seal_is_written_as_evidence(self):
        self.journal.write("gate.event", "exec.1", i=1)
        seal = self.journal.seal()
        lines = self.path.read_text(encoding="utf-8").splitlines()
        last = json.loads(lines[-1])
        self.assertIn(last["event"], ("journal.seal", "journal.sealed"))
        self.assertEqual(last["chain_sha256"], seal["chain"])


# ---------------------------------------------------------------------------
# H6 — concurrency of the activation gate
# ---------------------------------------------------------------------------


class TestActivationGateUnderConcurrency(FixtureCase):
    def test_parallel_activations_never_exceed_the_selection(self):
        runtime = self.repo.runtime(permissions=permission_list())
        execution = runtime.start_execution("fixture hardening task")
        found = execution.discover(explicit={"capabilities": ["test-capability"]})
        execution.select(found, ids=[FIXTURE_WRITER])
        barrier = threading.Barrier(6)
        results: list[object] = []
        lock = threading.Lock()

        def worker(cid: str) -> None:
            barrier.wait()
            try:
                execution.activate([cid])
                outcome: object = "activated"
            except PersonalSetupError as exc:
                outcome = exc.details.get("detail_code") or exc.code
            with lock:
                results.append(outcome)

        threads = [
            threading.Thread(target=worker, args=(cid,))
            for cid in [
                FIXTURE_WRITER, FIXTURE_WRITER, FIXTURE_BUILDER,
                FIXTURE_BUILDER, FIXTURE_WRITER, FIXTURE_BUILDER,
            ]
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(results), 6)
        self.assertEqual(sorted(execution.active), sorted([FIXTURE_SKILL, FIXTURE_WRITER]))
        self.assertNotIn(FIXTURE_BUILDER, execution.active)

    def test_close_during_activation_never_leaves_a_stale_scope(self):
        runtime = self.repo.runtime(permissions=permission_list())
        execution = runtime.start_execution("fixture hardening task")
        found = execution.discover(explicit={"capabilities": ["writing-capability"]})
        execution.select(found, ids=[FIXTURE_WRITER])
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                execution.activate([FIXTURE_WRITER])
            except BaseException as exc:  # noqa: BLE001 - collected on purpose
                errors.append(exc)

        thread = threading.Thread(target=worker)
        thread.start()
        execution.close(reason="raced")
        thread.join()
        self.assertEqual(execution.active, {})
        for error in errors:
            self.assertIsInstance(error, (ExecutionClosedError, PersonalSetupError))


# ---------------------------------------------------------------------------
# H7 — the CLI is a host, not a self-service grant
# ---------------------------------------------------------------------------


class TestCliHostAuthority(unittest.TestCase):
    def run_pspec(self, *args: str) -> tuple[int, dict]:
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "bin" / "pspec"), *args],
            capture_output=True, text=True, cwd=str(REPO_ROOT), timeout=180,
        )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:  # pragma: no cover - diagnostic
            raise AssertionError(result.stdout + result.stderr)
        return result.returncode, payload

    def test_cli_refuses_shell_and_secrets(self):
        for permission in ("shell:execute", "secret:read"):
            code, payload = self.run_pspec(
                "run", "--task", MARKETING_TASK, "--grant", permission
            )
            self.assertNotEqual(code, 0, permission)
            self.assertEqual(payload["error"]["details"]["detail_code"], "GRANT_NOT_AUTHORISED")

    def test_cli_cannot_activate_what_discovery_did_not_present(self):
        code, payload = self.run_pspec(
            "run", "--task", MARKETING_TASK, "--profile", "builder",
            "--activate", SOFTWARE_ENGINEER,
        )
        self.assertNotEqual(code, 0, payload)
        self.assertEqual(payload["error"]["code"], "EMPTY_SELECTION")

    def test_cli_narrows_a_selection_with_activate(self):
        code, payload = self.run_pspec(
            "run", "--task", MARKETING_TASK, "--profile", "builder",
            "--activate", COPYWRITER,
        )
        self.assertEqual(code, 0, payload)
        activated = payload["activation"]["activated"]
        self.assertIn(COPYWRITER, activated)
        self.assertNotIn(SOFTWARE_ENGINEER, activated)

    def test_cli_closes_the_execution_and_revokes_receipts(self):
        code, payload = self.run_pspec("run", "--task", MARKETING_TASK)
        self.assertEqual(code, 0, payload)
        self.assertIn("receipts_revoked", payload["closed"])


if __name__ == "__main__":
    unittest.main()
