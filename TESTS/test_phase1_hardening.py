"""Adversarial tests for the Phase 1 hardening pass.

Every test here exists because a *reproduction* failed before the fix.  They are
grouped by defect, and each group starts with the attack rather than with the
expected behaviour:

  H1  activation without selection (the isolation bypass)
  H2  session lifecycle and revocation
  H3  the MCP facade as a hostile-input boundary
  H4  path containment of registry entries
  H5  journal integrity and retroactive edits
  H6  concurrency of the activation gate
  H7  the CLI host's own authority

The suite deliberately attacks the library API as hard as the MCP surface: the
facade is not the security boundary, the Execution is, and these tests say so.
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

from support import DEFAULT_PERMISSIONS, REPO_ROOT, RealRepoSession, TempRepo, permission_list

from personal_setup.errors import (
    ExecutionClosedError,
    PersonalSetupError,
    RegistryError,
    ScopeViolationError,
    SessionClosedError,
)
from personal_setup.execution import start_execution
from personal_setup.journal import Journal
from personal_setup.mcp import McpFacade
from personal_setup.permissions import PermissionSet
from personal_setup.policy import HostPolicy, profile_permissions
from personal_setup.registry import CapabilityRegistry
from personal_setup.session import PersonalSetupSession

MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."
ENGINEERING_TASK = "Analise e corrija um erro de código no módulo de pagamento."
COPYWRITER = "agent.marketing.copywriter"
DEVELOPER = "agent.engineering.developer"


def _restrictive_session(journal_root: Path | str) -> PersonalSetupSession:
    return PersonalSetupSession(
        REPO_ROOT, policy=HostPolicy.restrictive(), journal_root=journal_root
    )


# ---------------------------------------------------------------------------
# H1 — activation without selection
# ---------------------------------------------------------------------------


class TestActivationRequiresSelection(unittest.TestCase):
    """The gate lives in Execution, so it applies to *every* caller."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-h1-")
        self.session = _restrictive_session(self.tmp.name)

    def tearDown(self):
        self.session.close(reason="test")
        self.tmp.cleanup()

    def test_library_activate_without_discovery_is_refused(self):
        """The original defect: 3 components activated with zero discovery."""
        execution = self.session.start_execution(MARKETING_TASK)
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([COPYWRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")
        self.assertEqual(execution.active, {})
        self.assertEqual(execution.metrics()["files_read"], 0)
        # And the instructions never became readable.
        with self.assertRaises(ScopeViolationError):
            execution.read(COPYWRITER)
        execution.close()

    def test_discovery_alone_does_not_authorise_activation(self):
        """Discovery *presents*; only selection *chooses*."""
        execution = self.session.start_execution(ENGINEERING_TASK)
        found = execution.discover()
        presented = {c.id for c in found.candidates}
        self.assertIn(DEVELOPER, presented)
        # The execution records who presented it, and refuses to activate it.
        self.assertIn(DEVELOPER, execution.discovered_components)
        self.assertNotIn(DEVELOPER, execution.selected_components)
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([DEVELOPER])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        self.assertEqual(
            ctx.exception.details["presented_but_not_selected"], [DEVELOPER]
        )
        execution.close()

    def test_code_distinguishes_never_presented_from_not_selected(self):
        """The two refusals mean different things and must not be conflated."""
        execution = self.session.start_execution(MARKETING_TASK)
        execution.discover()
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate(["agent.engineering.debugger"])
        self.assertEqual(ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")
        self.assertEqual(
            ctx.exception.details["never_discovered"], ["agent.engineering.debugger"]
        )
        execution.close()

    def test_a_component_rejected_by_selection_cannot_be_activated(self):
        """Reproduced defect: rejected-for-missing-permission, then activated."""
        execution = self.session.start_execution(ENGINEERING_TASK)
        found = execution.discover()
        selection = execution.select(found, ids=[DEVELOPER])
        self.assertEqual(selection.selected, [])
        self.assertEqual(selection.rejected[0]["reason"], "missing_permissions")
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate([DEVELOPER])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        self.assertEqual(execution.active, {})
        execution.close()

    def test_selection_is_not_reusable_after_deactivation(self):
        """Revoking a component must not leave a standing authorisation."""
        session = PersonalSetupSession(REPO_ROOT, permissions=permission_list(),
                                       journal_root=self.tmp.name)
        try:
            execution = session.start_execution(MARKETING_TASK)
            found = execution.discover()
            execution.select(found, ids=[COPYWRITER])
            execution.activate([COPYWRITER])
            execution.deactivate(COPYWRITER)
            with self.assertRaises(ScopeViolationError) as ctx:
                execution.activate([COPYWRITER])
            self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
            execution.close()
        finally:
            session.close(reason="test")

    def test_the_gate_cannot_be_disabled_by_an_argument(self):
        """No keyword argument exists that widens the authorisation set."""
        execution = self.session.start_execution(MARKETING_TASK)
        with self.assertRaises(TypeError):
            execution.activate([COPYWRITER], allow_unselected=True)  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            execution.activate([COPYWRITER], skip_receipt=True)  # type: ignore[call-arg]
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
            execution = self.session.start_execution(MARKETING_TASK)
            with self.assertRaises(ScopeViolationError):
                execution.activate([COPYWRITER])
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
        execution = self.session.start_execution(MARKETING_TASK)
        found = execution.discover()
        execution.select(found, ids=[COPYWRITER])
        summary = execution.activate([COPYWRITER])
        self.assertIn("skill.marketing.direct-response-copywriting", summary["activated"])
        # ... but the dependency itself was never selectable on its own.
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.activate(["skill.marketing.market-research"])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        execution.close()

    def test_attack_does_not_poison_the_execution(self):
        """A refused activation leaves the execution usable and audited."""
        execution = self.session.start_execution(MARKETING_TASK)
        found = execution.discover()
        execution.select(found, ids=[COPYWRITER])
        for _ in range(3):
            with self.assertRaises(ScopeViolationError):
                execution.activate([DEVELOPER])
        self.assertEqual(execution.counters["denied_operations"], 3)
        execution.activate([COPYWRITER])
        self.assertIn("Instructions", execution.read(COPYWRITER)["content"])
        execution.close()

    def test_mcp_gate_and_library_gate_agree(self):
        """Two surfaces, one rule: same code, same effect."""
        facade = McpFacade(self.session)
        started = facade.handle("ps_start_execution", {"task": MARKETING_TASK})
        execution_id = started["execution_id"]
        result = facade.handle(
            "ps_activate", {"execution_id": execution_id, "component_ids": [COPYWRITER]}
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["details"]["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")
        execution = self.session.get_execution(execution_id)
        self.assertEqual(execution.active, {})
        self.assertEqual(execution.metrics()["files_read"], 0)


# ---------------------------------------------------------------------------
# H2 — session lifecycle and revocation
# ---------------------------------------------------------------------------


class TestSessionLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-h2-")
        self.session = PersonalSetupSession(
            REPO_ROOT, permissions=permission_list(), journal_root=self.tmp.name
        )
        self.facade = McpFacade(self.session)

    def tearDown(self):
        if not self.session.closed:
            self.session.close(reason="test-teardown")
        self.tmp.cleanup()

    def test_session_exposes_its_lifecycle(self):
        info = self.facade.handle("ps_session_info")
        self.assertTrue(info["ok"])
        self.assertTrue(info["open"])
        self.assertIsNone(info["closed_at"])

    def test_end_session_closes_executions_and_revokes_receipts(self):
        started = self.facade.handle("ps_start_execution", {"task": MARKETING_TASK})
        execution_id = started["execution_id"]
        discovered = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": execution_id}
        )
        token = discovered["discovery_receipt"]["receipt"]
        self.session.get_execution(execution_id).select(
            discovered_receipt_token := token, requested=[COPYWRITER]
        ) if False else None
        execution = self.session.get_execution(execution_id)
        execution.select(None, requested=[COPYWRITER], discovery_receipt=token)
        execution.activate([COPYWRITER])
        before = self.session.receipts.stats()["outstanding"]

        ended = self.facade.handle("ps_end_session", {"reason": "agent-finished"})
        self.assertTrue(ended["ok"], ended)
        summary = ended["session"]
        self.assertEqual(summary["executions_closed"], [execution_id])
        self.assertTrue(summary["closed"])
        self.assertIsNotNone(summary["closed_at"])
        self.assertIsNotNone(summary["journal_seal"])
        self.assertGreaterEqual(before, 0)
        self.assertNotIn(execution_id, self.session.executions)
        self.assertEqual(len(execution.active), 0)
        self.assertEqual(self.session.receipts.stats()["outstanding"], 0)

    def test_every_operation_after_end_session_is_refused(self):
        started = self.facade.handle("ps_start_execution", {"task": MARKETING_TASK})
        execution_id = started["execution_id"]
        self.facade.handle("ps_end_session", {})
        for method, params in (
            ("ps_describe", {}),
            ("ps_registry_query", {"category": "marketing"}),
            ("ps_start_execution", {"task": MARKETING_TASK}),
            ("ps_discover", {"task": MARKETING_TASK, "execution_id": execution_id}),
            ("ps_list_active", {"execution_id": execution_id}),
            ("ps_read", {"execution_id": execution_id, "component_id": COPYWRITER}),
            ("ps_tools", {"execution_id": execution_id}),
            ("ps_status", {"execution_id": execution_id}),
            ("ps_close", {"execution_id": execution_id}),
            ("ps_end_session", {}),
        ):
            result = self.facade.handle(method, params)
            self.assertFalse(result["ok"], method)
            self.assertEqual(result["error"]["code"], "SESSION_CLOSED", method)

    def test_library_surface_refuses_after_close(self):
        self.session.close(reason="test")
        with self.assertRaises(SessionClosedError):
            self.session.start_execution(MARKETING_TASK)
        with self.assertRaises(SessionClosedError):
            self.session.get_execution("exec.anything")
        with self.assertRaises(SessionClosedError):
            self.session.grant(["component:read"], purpose="too late")

    def test_close_is_idempotent_and_journalled(self):
        first = self.session.close(reason="first")
        second = self.session.close(reason="second")
        self.assertTrue(first["closed"])
        self.assertTrue(second["already_closed"])
        events = [r["event"] for r in self.session.journal.read()]
        self.assertEqual(events.count("session.closed"), 1)
        self.assertIn("journal.sealed", events)

    def test_session_closed_after_execution_close_keeps_working(self):
        """Closing one execution must not end the session."""
        execution = self.session.start_execution(MARKETING_TASK)
        execution.close()
        self.assertTrue(self.session.is_open)
        another = self.session.start_execution(MARKETING_TASK)
        self.assertIsNotNone(another.execution_id)
        another.close()

    def test_context_manager_closes_on_exit(self):
        with PersonalSetupSession(
            REPO_ROOT, permissions=permission_list(), journal_root=self.tmp.name
        ) as scoped:
            execution = scoped.start_execution(MARKETING_TASK)
            execution.close()
            session_id = scoped.session_id
        self.assertTrue(scoped.closed)
        self.assertEqual(scoped.session_id, session_id)


# ---------------------------------------------------------------------------
# H3 — the MCP facade as a hostile boundary
# ---------------------------------------------------------------------------


class TestMcpHostileInput(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-h3-")
        self.session = _restrictive_session(self.tmp.name)
        self.facade = McpFacade(self.session)

    def tearDown(self):
        self.session.close(reason="test")
        self.tmp.cleanup()

    def test_method_of_the_wrong_type_does_not_crash(self):
        """The reproduced defect: method=[] raised an unhashable TypeError."""
        for method in ([], {}, 3, None, True, ""):
            response = self.facade.handle_json(json.dumps({"method": method, "params": {}}))
            payload = json.loads(response)
            self.assertFalse(payload["ok"], method)
            self.assertEqual(payload["error"]["code"], "INVALID_METHOD", method)

    def test_params_must_be_an_object(self):
        for params in ([], "x", 3, True):
            payload = json.loads(
                self.facade.handle_json(json.dumps({"method": "ps_describe", "params": params}))
            )
            self.assertFalse(payload["ok"], params)
            self.assertEqual(payload["error"]["code"], "INVALID_PARAMS", params)

    def test_non_object_request_is_refused(self):
        for body in ("[]", '"text"', "3", "null", "[[1]]"):
            payload = json.loads(self.facade.handle_json(body))
            self.assertFalse(payload["ok"], body)
            self.assertIn(payload["error"]["code"], {"INVALID_REQUEST", "INVALID_METHOD"})

    def test_broken_json_is_answered_not_raised(self):
        for body in ("{", "not json at all", ""):
            payload = json.loads(self.facade.handle_json(body))
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"]["code"], "INVALID_JSON")

    def test_runtime_error_becomes_data_and_is_journalled(self):
        """A defect inside a handler must not escape the transport."""

        def explode(**_kwargs):
            raise RuntimeError("handler exploded")

        self.facade.ops["ps_describe"].handler = explode
        payload = self.facade.handle("ps_describe")
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "INTERNAL_ERROR")
        self.assertNotIn("handler exploded", json.dumps(payload["error"]))
        events = [r["event"] for r in self.session.security_log.read()]
        self.assertIn("mcp.internal_error", events)

    def test_deeply_invalid_arguments_are_rejected_before_dispatch(self):
        started = self.facade.handle("ps_start_execution", {"task": MARKETING_TASK})
        execution_id = started["execution_id"]
        cases = [
            ("ps_activate", {"execution_id": execution_id, "component_ids": []}),
            ("ps_activate", {"execution_id": execution_id, "component_ids": "not-a-list"}),
            ("ps_activate", {"execution_id": execution_id, "component_ids": [1, 2]}),
            ("ps_select", {"execution_id": execution_id, "candidate_ids": [], "discovery_receipt": ""}),
            ("ps_read", {"execution_id": execution_id, "component_id": 3}),
            ("ps_call_tool", {"execution_id": execution_id, "name": None}),
            ("ps_start_execution", {"task": "ab"}),
            ("ps_start_execution", {"task": MARKETING_TASK, "profile": "root"}),
        ]
        for method, params in cases:
            result = self.facade.handle(method, params)
            self.assertFalse(result["ok"], (method, params))
            self.assertEqual(result["error"]["code"], "INVALID_PARAMS", (method, params))

    def test_no_runtime_object_escapes_in_an_error(self):
        started = self.facade.handle("ps_start_execution", {"task": MARKETING_TASK})
        execution_id = started["execution_id"]
        result = self.facade.handle(
            "ps_read", {"execution_id": execution_id, "component_id": COPYWRITER}
        )
        self.assertFalse(result["ok"])
        blob = json.dumps(result)
        for forbidden in ("<personal_setup", "object at 0x", "PermissionSet", "Execution object"):
            self.assertNotIn(forbidden, blob)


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
        self._rewrite_path("rule.global.context-economy", "../secret.md")
        with self.assertRaises(RegistryError) as ctx:
            self._loader().load("rule.global.context-economy")
        self.assertEqual(ctx.exception.details["detail_code"], "PATH_ESCAPES_ROOT")
        self.assertNotIn("LEAK", str(ctx.exception.details))

    def test_absolute_path_is_refused(self):
        self._rewrite_path("rule.global.context-economy", "/etc/passwd")
        with self.assertRaises(RegistryError) as ctx:
            self._loader().load("rule.global.context-economy")
        self.assertEqual(ctx.exception.details["detail_code"], "PATH_ESCAPES_ROOT")

    def test_symlink_that_escapes_is_refused(self):
        outside = self.root.parent / "outside.md"
        outside.write_text("```personal-setup:metadata\nid: rule.global.context-economy\n```\n\n## x\nLEAK")
        link = self.root / "RULES" / "global" / "linked.md"
        if link.exists():
            link.unlink()
        link.symlink_to(outside)
        self._rewrite_path("rule.global.context-economy", "RULES/global/linked.md")
        with self.assertRaises(RegistryError) as ctx:
            self._loader().load("rule.global.context-economy")
        self.assertEqual(ctx.exception.details["detail_code"], "PATH_ESCAPES_ROOT")

    def test_traversal_is_refused_before_any_read(self):
        """No component bytes are read when the path is refused."""
        secret = self.root.parent / "secret2.md"
        secret.write_text("```personal-setup:metadata\nid: rule.global.context-economy\n```\n")
        self._rewrite_path("rule.global.context-economy", "../secret2.md")
        loader = self._loader()
        try:
            loader.load("rule.global.context-economy")
        except RegistryError:
            pass
        self.assertEqual(loader.files_opened(), [])

    def test_legitimate_relative_path_still_loads(self):
        loader = self._loader()
        loaded = loader.load("rule.global.context-economy")
        self.assertTrue(loaded.content)
        self.assertEqual(loader.files_opened().count(str(self.root / "RULES/global/context-economy.md")), 1)


# ---------------------------------------------------------------------------
# H5 — journal integrity
# ---------------------------------------------------------------------------


class TestJournalIntegrity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-h5-")
        self.path = Path(self.tmp.name) / "journal.jsonl"
        self.journal = Journal(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_seal_commits_to_every_record(self):
        for i in range(5):
            self.journal.write("event.a", "exec.1", index=i)
        seal = self.journal.seal()
        self.assertEqual(seal["records"], 5)
        self.assertEqual(len(seal["chain"]), 64)

    def test_editing_an_old_record_changes_the_digest(self):
        for i in range(4):
            self.journal.write("event.a", "exec.1", index=i)
        original = self.journal.digest()["chain"]
        lines = self.path.read_text(encoding="utf-8").splitlines()
        tampered = json.loads(lines[1])
        tampered["index"] = 999
        lines[1] = json.dumps(tampered, separators=(",", ":"))
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertNotEqual(Journal(self.path).digest()["chain"], original)

    def test_removing_a_record_changes_the_digest(self):
        for i in range(4):
            self.journal.write("event.a", "exec.1", index=i)
        original = self.journal.digest()["chain"]
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
        self.assertNotEqual(Journal(self.path).digest()["chain"], original)

    def test_reordering_records_changes_the_digest(self):
        for i in range(4):
            self.journal.write("event.a", "exec.1", index=i)
        original = self.journal.digest()["chain"]
        lines = self.path.read_text(encoding="utf-8").splitlines()
        lines[0], lines[2] = lines[2], lines[0]
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertNotEqual(Journal(self.path).digest()["chain"], original)

    def test_seal_is_written_as_evidence(self):
        self.journal.write("event.a", "exec.1")
        self.journal.seal()
        records = self.journal.read(events=["journal.sealed"])
        self.assertEqual(len(records), 1)
        self.assertEqual(len(records[0]["chain_sha256"]), 64)


# ---------------------------------------------------------------------------
# H6 — concurrency of the activation gate
# ---------------------------------------------------------------------------


class TestActivationGateUnderConcurrency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-h6-")
        self.session = PersonalSetupSession(
            REPO_ROOT, permissions=permission_list(), journal_root=self.tmp.name
        )

    def tearDown(self):
        self.session.close(reason="test")
        self.tmp.cleanup()

    def test_parallel_activations_never_exceed_the_selection(self):
        execution = self.session.start_execution(MARKETING_TASK)
        found = execution.discover()
        execution.select(found, ids=[COPYWRITER])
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
            for cid in [COPYWRITER, COPYWRITER, DEVELOPER, DEVELOPER, COPYWRITER, DEVELOPER]
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(results), 6)
        self.assertEqual(sorted(execution.active), [
            COPYWRITER,
            "rule.global.context-economy",
            "skill.marketing.direct-response-copywriting",
        ])
        self.assertFalse(
            any(r.startswith("agent.engineering") for r in execution.active),
            execution.active,
        )

    def test_close_during_activation_never_leaves_a_stale_scope(self):
        execution = self.session.start_execution(MARKETING_TASK)
        found = execution.discover()
        execution.select(found, ids=[COPYWRITER])
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                execution.activate([COPYWRITER])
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
            "--activate", DEVELOPER,
        )
        self.assertNotEqual(code, 0, payload)
        self.assertEqual(payload["error"]["code"], "EMPTY_SELECTION")

    def test_cli_narrows_a_selection_with_activate(self):
        code, payload = self.run_pspec(
            "run", "--task", ENGINEERING_TASK, "--profile", "builder",
            "--activate", "agent.engineering.debugger",
        )
        self.assertEqual(code, 0, payload)
        activated = payload["activation"]["activated"]
        self.assertIn("agent.engineering.debugger", activated)
        self.assertNotIn("agent.engineering.developer", activated)

    def test_cli_ends_the_session(self):
        code, payload = self.run_pspec("run", "--task", MARKETING_TASK)
        self.assertEqual(code, 0, payload)
        self.assertIn("receipts_revoked", payload["closed"])


if __name__ == "__main__":
    unittest.main()
