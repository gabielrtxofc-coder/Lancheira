"""Adversarial tests for the security remediation.

Each test class targets a finding from the independent audit and asserts the
*attack* fails.  Where a test encodes behaviour that did not exist before the
fix, the docstring says what the pre-fix runtime did, so a reviewer can diff
intent against implementation.

Findings:
  1. Permission escalation — an agent could grant itself permissions through
     ``start_execution(permissions=[...])`` in the library.
  2. Forged discovery receipts — selection accepted arbitrary registered ids
     with no prior discovery, then minted activation receipts from them.
  3. Disabled components — only discovery filtered ``status: disabled``;
     selection, dependency resolution, planning, activation, loading and tool
     execution all let it through.

The tests run against a fixture catalog (``*.test.*`` ids) and the CLI, so they
validate the runtime mechanisms independent of the official catalog.  The MCP
facade that used to be a second surface here is gone (ADR-014); the library
``Execution`` is and remains the enforcement boundary.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import (
    DEFAULT_PERMISSIONS,
    FIXTURE_BUILDER,
    FIXTURE_WRITER,
    REPO_ROOT,
    TempRepo,
    add_standard_catalog,
    register_echo_handler,
)

from personal_setup.discovery import Candidate
from personal_setup.errors import (
    AuthorityError,
    PermissionDeniedError,
    ReceiptError,
    ScopeViolationError,
    UnavailableComponentError,
)
from personal_setup.execution import start_execution
from personal_setup.policy import (
    PERMISSION_PROFILES,
    DiscoveryReceipt,
    HostPolicy,
    ReceiptLedger,
    profile_permissions,
)
from personal_setup.registry import CapabilityRegistry
from personal_setup.runtime import PersonalSetupRuntime

TASK = "adversarial briefing task"
MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."

#: Permissions the audit proved an agent could award itself.  None of these may
#: ever appear in the effective set of an execution started from a restrictive
#: policy without an explicit host grant.
SENSITIVE = [
    "shell:execute",
    "filesystem:write",
    "code:execute",
    "network:http",
    "secret:read",
    "*",
]


class FixtureCase(unittest.TestCase):
    """Fixture catalog plus a runtime with a realistic host policy."""

    def setUp(self):
        self.repo = TempRepo()
        add_standard_catalog(self.repo)
        register_echo_handler()
        self.policy = HostPolicy(
            authority=profile_permissions("operator"),
            default_profile="default",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            grantable=profile_permissions("operator"),
            label="adversarial-host",
        )
        self.runtime = self.repo.runtime(policy=self.policy)
        self.execution = self.runtime.start_execution(TASK)

    def tearDown(self):
        if not self.execution.closed:
            self.execution.close(reason="teardown")
        self.repo.cleanup()


# ---------------------------------------------------------------------------
# Finding 1 — permission escalation
# ---------------------------------------------------------------------------


class TestNoSelfGrant(FixtureCase):
    """The agent must never be able to award itself a permission."""

    def test_sensitive_permissions_cannot_be_requested(self):
        """Pre-fix: start_execution(permissions=[...]) granted the list verbatim."""
        for perm in SENSITIVE:
            with self.subTest(perm=perm):
                with self.assertRaises(AuthorityError) as ctx:
                    self.runtime.start_execution(TASK, permissions=["component:read", perm])
                self.assertEqual(
                    ctx.exception.details["detail_code"], "PERMISSION_CEILING_EXCEEDED"
                )

    def test_each_sensitive_permission_is_refused_individually(self):
        for perm in SENSITIVE:
            with self.subTest(perm=perm):
                with self.assertRaises(AuthorityError):
                    start_execution(
                        self.runtime,
                        TASK,
                        permissions=[perm],
                        permissions_profile="default",
                    )

    def test_no_execution_is_created_when_the_request_is_refused(self):
        before = len(self.runtime.executions)
        with self.assertRaises(AuthorityError):
            self.runtime.start_execution(TASK, permissions=["shell:execute"])
        self.assertEqual(len(self.runtime.executions), before)

    def test_policy_profile_is_a_ceiling_even_without_extra_permissions(self):
        execution = self.runtime.start_execution(TASK, permissions_profile="readonly")
        try:
            self.assertNotIn("shell:execute", execution.permissions.granted)
            self.assertNotIn("filesystem:write", execution.permissions.granted)
            self.assertNotIn("component:activate", execution.permissions.granted)
        finally:
            execution.close()

    def test_profile_outside_host_allowlist_is_refused(self):
        policy = HostPolicy(
            authority=profile_permissions("operator"),
            default_profile="default",
            allow_profiles=frozenset({"readonly"}),
            grantable=profile_permissions("readonly"),
            label="allowlist-host",
        )
        runtime = self.repo.runtime(policy=policy)
        with self.assertRaises(AuthorityError) as ctx:
            runtime.start_execution(TASK, permissions_profile="builder")
        self.assertEqual(ctx.exception.details["detail_code"], "PROFILE_NOT_PERMITTED")

    def test_unknown_profile_is_refused(self):
        with self.assertRaises(AuthorityError) as ctx:
            self.runtime.start_execution(TASK, permissions_profile="root")
        self.assertIn(
            ctx.exception.details["detail_code"],
            {"PROFILE_NOT_PERMITTED", "UNKNOWN_PROFILE"},
        )

    def test_unknown_permission_string_cannot_smuggle_authority(self):
        with self.assertRaises(AuthorityError):
            self.runtime.start_execution(
                TASK, permissions=["component:read", "totally:made-up"]
            )


class TestLibraryParity(FixtureCase):
    """Execution requests can only narrow what the host already allows."""

    def test_library_start_execution_cannot_widen(self):
        """Pre-fix: start_execution(permissions=[...]) granted the list verbatim."""
        execution = self.runtime.start_execution(
            TASK,
            permissions=["component:read", "component:activate"],
            permissions_profile="default",
        )
        try:
            self.assertNotIn("shell:execute", execution.permissions.granted)
            self.assertNotIn("secret:read", execution.permissions.granted)
        finally:
            execution.close()

    def test_execution_permissions_can_only_narrow(self):
        execution = self.runtime.start_execution(
            TASK,
            permissions=["component:read"],
            permissions_profile="builder",
        )
        try:
            self.assertEqual(sorted(execution.permissions.granted), ["component:read"])
        finally:
            execution.close()

    def test_ceiling_is_recorded_on_the_execution(self):
        execution = self.runtime.start_execution(TASK, permissions_profile="builder")
        try:
            self.assertIn("filesystem:write", execution.permission_ceiling.granted)
        finally:
            execution.close()


class TestHostGrantStillWorks(unittest.TestCase):
    """The fix must not degenerate into 'no extra permissions, ever'."""

    def setUp(self):
        self.repo = TempRepo()
        add_standard_catalog(self.repo)

    def tearDown(self):
        self.repo.cleanup()

    def test_host_grant_is_honoured_for_a_grantable_permission(self):
        policy = HostPolicy(
            authority=profile_permissions("builder"),
            default_profile="default",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            grantable=profile_permissions("builder"),
            label="grant-host",
        )
        runtime = self.repo.runtime(policy=policy)
        runtime.grant(["filesystem:write"], purpose="legitimate need", execution_id="")
        execution = runtime.start_execution(TASK)
        try:
            self.assertIn("filesystem:write", execution.permissions.granted)
        finally:
            execution.close()

    def test_grant_outside_grantable_is_refused_and_journalled_as_denied(self):
        policy = HostPolicy.restrictive(label="no-grants")
        runtime = self.repo.runtime(policy=policy)
        with self.assertRaises(AuthorityError) as ctx:
            runtime.grant(["shell:execute"], purpose="social engineering", execution_id="")
        self.assertEqual(ctx.exception.details["detail_code"], "GRANT_NOT_AUTHORISED")
        security = runtime.security_log.read()
        self.assertTrue(
            any(e["event"] == "authority.grant_refused" for e in security), security
        )

    def test_default_policy_grants_nothing_extra(self):
        policy = HostPolicy.restrictive()
        self.assertEqual(policy.grantable.granted, set())

    def test_a_profile_within_the_ceiling_still_provides_its_permissions(self):
        """Legitimate broader work must remain possible: builder grants code:execute."""
        from personal_setup.permissions import PermissionSet

        policy = HostPolicy(
            authority=profile_permissions("builder"),
            default_profile="default",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            grantable=PermissionSet.from_iterable(["code:execute"]),
            label="builder-host",
        )
        runtime = self.repo.runtime(policy=policy)
        execution = runtime.start_execution(TASK, permissions_profile="builder")
        try:
            self.assertIn("code:execute", execution.permissions.granted)
            self.assertIn("filesystem:write", execution.permissions.granted)
        finally:
            execution.close()


# ---------------------------------------------------------------------------
# Finding 2 — forged discovery receipts
# ---------------------------------------------------------------------------


class TestSelectionRequiresDiscovery(FixtureCase):
    """Selection must rest on a discovery this execution actually performed."""

    def test_direct_known_id_cannot_be_selected_without_discovery(self):
        """The selection API must not build candidates from arbitrary registered ids."""
        with self.assertRaises(ReceiptError) as ctx:
            self.execution.select(None, ids=[FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_REQUIRED")

    def test_library_select_with_fabricated_candidates_is_refused(self):
        forged = [
            Candidate(id=FIXTURE_WRITER, type="agent", category="test", score=99.0)
        ]
        with self.assertRaises(ReceiptError) as ctx:
            self.execution.select(forged)
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_REQUIRED")
        self.assertFalse(self.runtime.has_receipt(FIXTURE_WRITER))

    def test_fabricated_candidate_yields_no_activation_receipt(self):
        forged = [
            Candidate(id=FIXTURE_WRITER, type="agent", category="test", score=99.0)
        ]
        with self.assertRaises(ReceiptError):
            self.execution.select(forged)
        self.assertEqual(self.runtime.activation_receipts, {})

    def test_unknown_receipt_token_is_refused(self):
        with self.assertRaises(ReceiptError) as ctx:
            self.execution.select(
                None, ids=[FIXTURE_WRITER], discovery_receipt="rcpt_forged"
            )
        self.assertIn(
            ctx.exception.details["detail_code"],
            {"RECEIPT_UNKNOWN", "RECEIPT_INVALID"},
        )

    def test_candidate_not_presented_by_the_discovery_is_dropped(self):
        found = self.execution.discover(explicit={"capabilities": ["writing-capability"]})
        presented = {c.id for c in found.candidates}
        self.assertIn(FIXTURE_WRITER, presented)
        selection = self.execution.select(
            found, ids=[FIXTURE_WRITER, "agent.test.not-presented"]
        )
        self.assertEqual([s["id"] for s in selection.selected], [FIXTURE_WRITER])
        self.assertIn(
            "agent.test.not-presented",
            [r["id"] for r in selection.rejected],
        )

    def test_mixed_selection_keeps_only_discovered_ids(self):
        found = self.execution.discover(explicit={"capabilities": ["test-capability"]})
        forged = list(found.candidates) + [
            Candidate(id="agent.test.ghost", type="agent", category="test", score=99.0)
        ]
        selection = self.execution.select(forged, ids=[c.id for c in found.candidates] + ["agent.test.ghost"])
        ids = [s["id"] for s in selection.selected]
        self.assertNotIn("agent.test.ghost", ids)

    def test_receipt_replayed_within_the_same_execution_is_refused(self):
        found = self.execution.discover(explicit={"capabilities": ["test-capability"]})
        token = found.discovery_receipt_token
        self.execution.select(None, discovery_receipt=token, ids=[FIXTURE_WRITER])
        with self.assertRaises(ReceiptError) as ctx:
            self.execution.select(None, discovery_receipt=token, ids=[FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_REPLAYED")

    def test_receipt_cannot_cross_executions(self):
        found = self.execution.discover(explicit={"capabilities": ["test-capability"]})
        token = found.discovery_receipt_token
        other = self.runtime.start_execution(TASK)
        try:
            with self.assertRaises(ReceiptError) as ctx:
                other.select(None, discovery_receipt=token, ids=[FIXTURE_WRITER])
            self.assertIn(
                ctx.exception.details["detail_code"],
                {"RECEIPT_WRONG_EXECUTION", "RECEIPT_UNKNOWN", "RECEIPT_WRONG_RUNTIME"},
            )
        finally:
            other.close()

    def test_receipt_cannot_cross_runtimes(self):
        found = self.execution.discover(explicit={"capabilities": ["test-capability"]})
        token = found.discovery_receipt_token
        other = self.repo.runtime(policy=self.policy)
        other_exec = other.start_execution(TASK)
        try:
            with self.assertRaises(ReceiptError) as ctx:
                other_exec.select(None, discovery_receipt=token, ids=[FIXTURE_WRITER])
            self.assertIn(
                ctx.exception.details["detail_code"],
                {"RECEIPT_UNKNOWN", "RECEIPT_WRONG_EXECUTION", "RECEIPT_WRONG_RUNTIME"},
            )
        finally:
            other_exec.close()

    def test_receipt_expiry_is_enforced(self):
        found = self.execution.discover(explicit={"capabilities": ["test-capability"]})
        token = found.discovery_receipt_token
        stored = self.runtime.receipts._receipts[token]
        self.runtime.receipts._receipts[token] = dataclasses.replace(
            stored, expires_at_ns=stored.issued_at_ns - 1
        )
        with self.assertRaises(ReceiptError) as ctx:
            self.execution.select(None, discovery_receipt=token, ids=[FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_EXPIRED")

    def test_activation_rejects_a_component_never_discovered(self):
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.activate([FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")

    def test_activation_rejects_a_component_discovered_in_another_execution(self):
        self.execution.discover(explicit={"capabilities": ["test-capability"]})
        self.execution.select(None, ids=[FIXTURE_WRITER])
        other = self.runtime.start_execution(TASK)
        try:
            # The writer is presented in this execution too, but this execution's
            # selection never chose it — what another execution selected is
            # irrelevant here.
            other.discover(explicit={"capabilities": ["test-capability"]})
            other.select(None, ids=[FIXTURE_BUILDER])
            with self.assertRaises(ScopeViolationError) as ctx:
                other.activate([FIXTURE_WRITER])
            self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        finally:
            other.close()

    def test_env_waiver_is_gone(self):
        """The old PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION bypass must not exist."""
        os.environ["PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION"] = "1"
        self.addCleanup(os.environ.pop, "PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION", None)
        with self.assertRaises(ScopeViolationError):
            self.execution.activate([FIXTURE_WRITER])

    def test_receipts_are_revoked_on_close(self):
        found = self.execution.discover(explicit={"capabilities": ["test-capability"]})
        token = found.discovery_receipt_token
        self.execution.select(None, discovery_receipt=token, ids=[FIXTURE_WRITER])
        self.execution.activate([FIXTURE_WRITER])
        self.assertTrue(self.runtime.receipts.stats()["issued"] >= 1)
        self.execution.close()
        stats = self.runtime.receipts.stats()
        self.assertEqual(stats["claimed"], 0)

    def test_forged_receipt_object_is_not_accepted(self):
        """Even a correctly-shaped object cannot substitute for a ledger token."""
        forged = DiscoveryReceipt(
            token="rcpt_forged",
            execution_id=self.execution.execution_id,
            runtime_id=self.runtime.runtime_id,
            component_ids=(FIXTURE_WRITER,),
            task_id="t",
            issued_at_ns=1,
            expires_at_ns=10**30,
            discovery_ref="d",
        )
        self.execution.discover(explicit={"capabilities": ["test-capability"]})
        with self.assertRaises(ReceiptError) as ctx:
            self.execution.select(
                None, ids=[FIXTURE_WRITER], discovery_receipt=forged.token
            )
        self.assertIn(
            ctx.exception.details["detail_code"], {"RECEIPT_UNKNOWN", "RECEIPT_INVALID"}
        )

    def test_receipt_is_bound_to_the_registry_ids_it_presented(self):
        """A receipt for one discovery cannot be re-pointed at other ids."""
        found = self.execution.discover(explicit={"capabilities": ["writing-capability"]})
        token = found.discovery_receipt_token
        selection = self.execution.select(
            found.candidates, discovery_receipt=token, ids=[FIXTURE_BUILDER]
        )
        self.assertEqual(selection.selected, [])
        rejected = {r["id"]: r["reason"] for r in selection.rejected}
        self.assertEqual(rejected.get(FIXTURE_BUILDER), "not_in_discovery")


# ---------------------------------------------------------------------------
# Finding 3 — disabled components
# ---------------------------------------------------------------------------


class TestDisabledComponents(unittest.TestCase):
    """A component with ``status: disabled`` must be unavailable at every layer."""

    def setUp(self):
        self.repo = TempRepo()
        self.repo.add_component(
            cid="skill.t.disabled", ctype="skill", category="testing",
            name="Disabled Skill", capabilities=["magic-capability"], status="disabled",
            tags=["testing"],
        )
        self.repo.add_component(
            cid="skill.t.needs-disabled", ctype="skill", category="testing",
            name="Depends On Disabled", capabilities=["needs-capability"],
            dependencies=[{"id": "skill.t.disabled", "kind": "required"}],
            tags=["testing"],
        )
        self.repo.add_component(
            cid="skill.t.healthy", ctype="skill", category="testing",
            name="Healthy Skill", capabilities=["healthy-capability"], tags=["testing"],
        )
        CapabilityRegistry.build(self.repo.root)
        self.runtime = self.repo.runtime(permissions=DEFAULT_PERMISSIONS)
        self.execution = self.runtime.start_execution(
            "Teste de capacidades",
            explicit={"capabilities": [
                "magic-capability", "needs-capability", "healthy-capability",
            ]},
        )

    def tearDown(self):
        if not self.execution.closed:
            self.execution.close(reason="teardown")
        self.repo.cleanup()

    def test_discovery_excludes_it(self):
        found = self.execution.discover(limit=50)
        ids = {c.id for c in found.candidates}
        self.assertNotIn("skill.t.disabled", ids)
        self.assertTrue(
            any(e["id"] == "skill.t.disabled" and e["detail_code"] == "COMPONENT_DISABLED"
                for e in found.excluded)
        )

    def test_selection_never_returns_it(self):
        found = self.execution.discover(limit=50)
        selection = self.execution.select(found)
        selected = {s["id"] for s in selection.selected}
        self.assertNotIn("skill.t.disabled", selected)
        # The dependent is rejected at selection time because its required
        # dependency is unavailable — the agent never gets a dead-end proposal.
        blocked = [
            r for r in selection.rejected if r["id"] == "skill.t.needs-disabled"
        ]
        self.assertTrue(blocked, selection.rejected)
        self.assertIn(
            "dependency_disabled",
            [b.get("reason") for b in blocked[0].get("blocked", [])],
        )

    def test_planning_on_it_is_refused(self):
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.plan(["skill.t.disabled"])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_DISABLED")
        self.assertEqual(ctx.exception.details["status"], "disabled")

    def test_planning_records_it_as_unavailable_before_execution(self):
        from personal_setup.resolver import DependencyResolver

        result = DependencyResolver(self.runtime.registry).resolve(
            ["skill.t.needs-disabled"], strict=False
        )
        self.assertFalse(result.ok)
        self.assertEqual([u["id"] for u in result.unavailable], ["skill.t.disabled"])

    def test_dependency_resolution_refuses_it(self):
        """The resolver is strict: a required dependency that is disabled is fatal.

        Tested at the resolver layer on purpose.  Through ``activate`` the
        selection gate answers first (the dependent can never be selected while
        its required dependency is unavailable), so the resolver's own refusal
        would be invisible -- and an untested layer is a broken layer.
        """
        from personal_setup.resolver import DependencyResolver

        with self.assertRaises(UnavailableComponentError) as ctx:
            DependencyResolver(self.runtime.registry).resolve(
                ["skill.t.needs-disabled"], strict=True
            )
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_DISABLED")
        self.assertEqual(ctx.exception.details["required_by"], "skill.t.needs-disabled")

    def test_selection_refuses_the_dependent_so_activation_never_reaches_it(self):
        """Order matters: the agent is refused *before* it holds a dead end."""
        found = self.execution.discover(limit=50)
        selection = self.execution.select(found)
        self.assertNotIn("skill.t.needs-disabled", [s["id"] for s in selection.selected])
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.activate(["skill.t.needs-disabled"])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        self.assertIn(
            "skill.t.needs-disabled", ctx.exception.details["presented_but_not_selected"]
        )
        self.assertEqual(self.execution.active, {})
        self.assertEqual(self.execution.metrics()["files_read"], 0)

    def test_plan_reports_it_rather_than_silently_approving(self):
        """plan() is a dry run: it must report the block, not return ok=True."""
        result = self.execution.plan(["skill.t.needs-disabled"])
        self.assertFalse(result.ok)
        self.assertEqual([u["id"] for u in result.unavailable], ["skill.t.disabled"])

    def test_activation_refuses_it(self):
        """A disabled component is refused even right after a valid selection."""
        found = self.execution.discover(limit=50)
        self.execution.select(found)
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.activate(["skill.t.disabled"])
        self.assertEqual(ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")
        self.assertEqual(
            ctx.exception.details["never_discovered"], ["skill.t.disabled"]
        )
        self.assertEqual(self.execution.active, {})

    def test_activation_refuses_a_healthy_component_that_depends_on_it(self):
        found = self.execution.discover(limit=50)
        self.execution.select(found)
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.activate(["skill.t.needs-disabled"])
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_NOT_SELECTED")
        self.assertEqual(self.execution.active, {})

    def test_loader_refuses_it_directly(self):
        with self.assertRaises(UnavailableComponentError) as ctx:
            self.execution.loader.load("skill.t.disabled")
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_DISABLED")

    def test_loader_refuses_it_through_load_many(self):
        with self.assertRaises(UnavailableComponentError):
            self.execution.loader.load_many(["skill.t.disabled"])

    def test_read_refuses_it(self):
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.read("skill.t.disabled")
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_DISABLED")

    def test_import_refuses_it(self):
        with self.assertRaises((ScopeViolationError, UnavailableComponentError)):
            self.execution.import_resource("skill.t.disabled")

    def test_healthy_component_is_unaffected(self):
        found = self.execution.discover(limit=50)
        selection = self.execution.select(found)
        ids = [s["id"] for s in selection.selected]
        self.assertIn("skill.t.healthy", ids)
        summary = self.execution.activate(["skill.t.healthy"])
        self.assertIn("skill.t.healthy", summary["activated"])

    def test_dependency_activation_after_selection_refuses_disabled(self):
        """Even after a selection, a disabled dependency cannot be pulled in.

        The parent is pinned by id (``ids`` bypasses the relevance floor but not
        the hard gates); it is still rejected because the dependency is
        unavailable, and activation refuses the dependency directly too.
        """
        found = self.execution.discover(limit=50)
        selection = self.execution.select(found, ids=["skill.t.needs-disabled"])
        self.assertEqual(selection.selected, [])
        self.assertIn(
            "dependency_disabled",
            [b.get("reason") for b in selection.rejected[0].get("blocked", [])],
        )
        with self.assertRaises(ScopeViolationError) as ctx:
            self.execution.activate(["skill.t.disabled"])
        self.assertEqual(ctx.exception.details["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")
        self.assertEqual(self.execution.metrics()["files_read"], 0)

    def test_disabling_after_activation_stops_tool_invocation(self):
        """A component disabled while active must stop executing immediately."""
        component_id = "tool.t.disabled-later"
        self.repo.add_component(
            cid=component_id, ctype="tool", category="testing", name="Tool",
            capabilities=["tool-capability"], grants=["tools:execute"],
            entrypoints="""entrypoints:
  tools:
    - name: test_adv_tool
      description: Test tool.
      input_schema: {type: object, properties: {}}
""",
        )
        CapabilityRegistry.build(self.repo.root)
        runtime = self.repo.runtime(permissions=DEFAULT_PERMISSIONS)
        from personal_setup.execution import register_tool_handler

        register_tool_handler("test_adv_tool", lambda args: {"ran": True})
        execution = runtime.start_execution(
            "Teste de ferramenta", explicit={"capabilities": ["tool-capability"]}
        )
        found = execution.discover(limit=50)
        execution.select(found)
        execution.activate([component_id])
        self.assertIn(component_id, execution.active)
        # Flip the on-disk status without touching the active set.
        path = next((self.repo.root / "TOOLS" / "testing").glob("*.md"))
        text = path.read_text().replace("status: stable", "status: disabled")
        path.write_text(text)
        runtime.rebuild_registry()
        self.assertIn(component_id, runtime.registry)
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.call_tool("test_adv_tool", {})
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_DISABLED")


class TestDeprecatedIsAlsoUnavailable(unittest.TestCase):
    """The same gate must cover deprecated/archived, not only disabled."""

    def setUp(self):
        self.repo = TempRepo()
        self.repo.add_component(
            cid="skill.t.deprecated", ctype="skill", category="testing",
            name="Deprecated", capabilities=["dep-cap"], status="deprecated",
        )
        CapabilityRegistry.build(self.repo.root)

    def tearDown(self):
        self.repo.cleanup()

    def test_deprecated_is_unavailable(self):
        runtime = self.repo.runtime(permissions=DEFAULT_PERMISSIONS)
        execution = runtime.start_execution("dep-cap testing")
        with self.assertRaises(ScopeViolationError):
            execution.plan(["skill.t.deprecated"])
        with self.assertRaises(UnavailableComponentError):
            execution.loader.load("skill.t.deprecated")


# ---------------------------------------------------------------------------
# Surface boundary
# ---------------------------------------------------------------------------


class TestInProcessBoundaryIsDeclared(unittest.TestCase):
    """Documents, and locks in, what the runtime does NOT defend against.

    A caller with direct access to the Python objects can mutate enforcement
    state. That is out of the threat model (an agent-facing surface is
    JSON-only, enforced by the CLI boundary and by never serialising runtime
    objects). These tests assert the boundary is where the documentation says
    it is, so that a future change that accidentally shrinks or moves it is
    noticed.
    """

    def test_execution_permissions_are_mutable_by_in_process_code(self):
        with TempRepo() as repo:
            add_standard_catalog(repo)
            runtime = repo.runtime()
            execution = runtime.start_execution(TASK)
            self.assertNotIn("shell:execute", execution.permissions.granted)
            # In-process code can do this. It is documented as out of scope
            # (LIMITATIONS.md); what is in scope is that no *agent* can, because
            # agent-facing outputs contain no object references.
            execution.permissions.add("shell:execute")
            self.assertIn("shell:execute", execution.permissions.granted)
            execution.close()

    def test_the_documented_boundary_matches_the_code(self):
        """The enforcement objects are reachable in-process — as documented."""
        from personal_setup.execution import Execution
        from personal_setup.policy import HostPolicy

        self.assertTrue(callable(HostPolicy.grant))
        self.assertTrue(callable(Execution.select))

        with TempRepo() as repo:
            add_standard_catalog(repo)
            runtime = repo.runtime()
            execution = runtime.start_execution(TASK)
            self.assertIsInstance(runtime.policy, HostPolicy)
            self.assertIsNotNone(execution.permission_ceiling)
            # ...but their serialised form is plain data, so nothing reaches a
            # caller who only receives what the runtime sends over the wire.
            described = json.dumps(runtime.describe())
            self.assertNotIn("HostPolicy", described)
            self.assertIsInstance(json.loads(described)["authority"], dict)
            execution.close()


# ---------------------------------------------------------------------------
# CLI parity
# ---------------------------------------------------------------------------


class TestCliParity(unittest.TestCase):
    """The CLI must refuse what the library refuses.

    These run against the real repository, so they use a real task.
    """

    def run_pspec(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "bin" / "pspec"), *args],
            capture_output=True, text=True, cwd=str(REPO_ROOT), timeout=120,
        )

    def test_cli_cannot_widen_beyond_operator(self):
        """--permission can only narrow within the profile, like the library."""
        result = self.run_pspec(
            "run", "--task", MARKETING_TASK, "--permission", "secret:read",
        )
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("secret:read", output)

    def test_cli_does_not_hand_itself_shell_or_secret_authority(self):
        """A command line must not be able to grant itself shell or secrets.

        This is the regression test for the defect where the CLI host built its
        ``grantable`` set as "every operator permission the default profile does
        not have" -- which is precisely ``shell:execute``.  The CLI host's
        ceiling is ``builder`` and its ``grantable`` set contains no sensitive
        domain that the host did not decide to delegate.
        """
        for permission in ("shell:execute", "secret:read", "browser:automate"):
            result = self.run_pspec(
                "run", "--task", MARKETING_TASK, "--profile", "default",
                "--grant", permission,
            )
            output = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, (permission, output))
            self.assertIn("GRANT_NOT_AUTHORISED", output, permission)

    def test_cli_grant_is_bounded_by_the_grantable_set(self):
        """--grant still works for a permission the host legitimately delegates."""
        result = self.run_pspec(
            "run", "--task", MARKETING_TASK, "--profile", "default",
            "--grant", "tools:execute",
        )
        output = result.stdout + result.stderr
        self.assertNotIn("GRANT_NOT_AUTHORISED", output)
        self.assertNotIn("PERMISSION_CEILING_EXCEEDED", output)
        payload = json.loads(result.stdout)
        self.assertIn("tools:execute", payload["status"]["permissions"]["granted"])

    def test_cli_default_profile_is_not_the_widest(self):
        """Fail-safe default: a bare `pspec run` must not be an operator run."""
        result = self.run_pspec("run", "--task", MARKETING_TASK)
        payload = json.loads(result.stdout)
        granted = payload["status"]["permissions"]["granted"]
        self.assertNotIn("filesystem:write", granted)
        self.assertNotIn("code:execute", granted)
        self.assertIn("component:read", granted)

    def test_cli_grant_outside_authority_is_refused(self):
        result = self.run_pspec(
            "run", "--task", MARKETING_TASK, "--grant", "secret:read",
        )
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("GRANT_NOT_AUTHORISED", output)


# ---------------------------------------------------------------------------
# Policy object invariants
# ---------------------------------------------------------------------------


class TestPolicyInvariants(unittest.TestCase):
    def test_grantable_cannot_exceed_authority(self):
        with self.assertRaises(AuthorityError) as ctx:
            HostPolicy(
                authority=profile_permissions("readonly"),
                default_profile="readonly",
                grantable=profile_permissions("operator"),
            )
        self.assertEqual(ctx.exception.details["detail_code"], "POLICY_INCONSISTENT")

    def test_narrowing_never_widens(self):
        policy = HostPolicy.restrictive()
        narrowed = policy.narrow(["component:read", "shell:execute"])
        self.assertTrue(narrowed.authority.holds("component:read"))
        self.assertFalse(narrowed.authority.holds("shell:execute"))
        self.assertFalse(narrowed.authority.holds("component:activate"))

    def test_runtime_rejects_permissions_outside_policy(self):
        # Passing an authority *and* a permission list is ambiguous: the host
        # must express authority in exactly one place.
        with self.assertRaises(AuthorityError) as ctx:
            PersonalSetupRuntime(
                REPO_ROOT,
                policy=HostPolicy.restrictive(), permissions=["shell:execute"],
            )
        self.assertEqual(ctx.exception.details["detail_code"], "POLICY_AMBIGUOUS")

    def test_explicit_permissions_are_checked_against_their_own_policy(self):
        # An explicit permissions list becomes its own policy, so it cannot be
        # "outside" it; but an execution request inside that runtime still
        # cannot exceed it.
        with TempRepo() as repo:
            add_standard_catalog(repo)
            runtime = repo.runtime(
                permissions=["component:read", "execution:manage", "task:intent"],
            )
            with self.assertRaises(AuthorityError) as ctx:
                runtime.start_execution(TASK, permissions=["shell:execute"])
            self.assertEqual(ctx.exception.details["detail_code"], "PERMISSION_CEILING_EXCEEDED")

    def test_default_runtime_without_host_policy_is_restrictive(self):
        with TempRepo() as repo:
            add_standard_catalog(repo)
            runtime = PersonalSetupRuntime(repo.root)
            self.assertNotIn("shell:execute", runtime.permissions.granted)
            self.assertEqual(runtime.policy.label, "implicit-restrictive")
            with self.assertRaises(AuthorityError):
                runtime.start_execution(TASK, permissions=["shell:execute"])

    def test_legacy_explicit_permissions_are_exact(self):
        with TempRepo() as repo:
            add_standard_catalog(repo)
            perms = ["component:read", "component:activate", "execution:manage", "task:intent"]
            runtime = repo.runtime(permissions=perms)
            self.assertEqual(set(runtime.permissions.granted), set(perms))
            execution = runtime.start_execution(TASK)
            self.assertEqual(set(execution.permissions.granted), set(perms))
            with self.assertRaises(AuthorityError):
                runtime.start_execution(TASK, permissions=["shell:execute"])
            execution.close()


class TestGrantPathIsAuditable(unittest.TestCase):
    def test_journal_records_the_effective_ceiling_and_policy(self):
        with TempRepo() as repo:
            add_standard_catalog(repo)
            policy = HostPolicy.restrictive(label="audit-host")
            runtime = repo.runtime(policy=policy)
            execution = runtime.start_execution(TASK, permissions_profile="readonly")
            started = [
                e for e in runtime.journal.read(execution_id=execution.execution_id)
                if e["event"] == "execution.started"
            ][0]
            self.assertIn("permission_ceiling", started)
            self.assertEqual(started["policy"], policy.fingerprint)
            self.assertNotIn("shell:execute", started["permission_ceiling"])
            execution.close()

    def test_denied_escalation_attempts_are_not_silent(self):
        with TempRepo() as repo:
            add_standard_catalog(repo)
            runtime = PersonalSetupRuntime(repo.root)
            with self.assertRaises(AuthorityError):
                runtime.start_execution(TASK, permissions=SENSITIVE)
            with self.assertRaises(AuthorityError):
                runtime.grant(["shell:execute"], purpose="escalation attempt")
            security = runtime.security_log.read()
            self.assertTrue(
                any(e["event"] == "authority.grant_refused" for e in security), security
            )


if __name__ == "__main__":
    unittest.main()
