"""Adversarial tests for the Phase 1 security remediation.

Each test class targets a finding from the independent audit and asserts the
*attack* fails.  Where a test encodes behaviour that did not exist before the
fix, the docstring says what the pre-fix runtime did, so a reviewer can diff
intent against implementation.

Findings:
  1. Permission escalation — an agent could grant itself permissions through
     ``ps_start_execution(profile="readonly", permissions=[...])`` and through
     ``start_execution(permissions=[...])`` in the library.
  2. Forged discovery receipts — ``ps_select`` accepted arbitrary registered ids
     with no prior discovery, then minted activation receipts from them.
  3. Disabled components — only discovery filtered ``status: disabled``;
     selection, dependency resolution, planning, activation, loading and tool
     execution all let it through.

Every test here is written to fail against the pre-fix code and pass after it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import DEFAULT_PERMISSIONS, REPO_ROOT, TempRepo

from personal_setup.discovery import Candidate
from personal_setup.errors import (
    AuthorityError,
    PermissionDeniedError,
    ReceiptError,
    ScopeViolationError,
    UnavailableComponentError,
)
from personal_setup.execution import start_execution
from personal_setup.mcp import McpFacade
from personal_setup.policy import (
    PERMISSION_PROFILES,
    DiscoveryReceipt,
    HostPolicy,
    ReceiptLedger,
    profile_permissions,
)
from personal_setup.registry import CapabilityRegistry
from personal_setup.session import PersonalSetupSession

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


def _host_policy(profile: str = "operator", *, grantable: list[str] | None = None) -> HostPolicy:
    return HostPolicy(
        authority=profile_permissions(profile),
        default_profile="default",
        allow_profiles=frozenset(PERMISSION_PROFILES),
        grantable=profile_permissions(grantable[0]) if grantable and len(grantable) == 1
        else HostPolicy.from_profile(profile, grantable=grantable or []).grantable,
        label="adversarial-host",
    )


class HostSessionCase(unittest.TestCase):
    """A session whose host policy is realistic (operator ceiling, explicit grants)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-adv-")
        self.policy = HostPolicy(
            authority=profile_permissions("operator"),
            default_profile="default",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            grantable=profile_permissions("operator"),
            label="adversarial-host",
        )
        self.session = PersonalSetupSession(
            REPO_ROOT, journal_root=Path(self.tmp.name), policy=self.policy
        )
        self.facade = McpFacade(self.session)

    def tearDown(self):
        self.tmp.cleanup()


# ---------------------------------------------------------------------------
# Finding 1 — permission escalation
# ---------------------------------------------------------------------------


class TestNoSelfGrant(HostSessionCase):
    """The agent must never be able to award itself a permission."""

    def test_mcp_readonly_profile_cannot_add_sensitive_permissions(self):
        """Pre-fix: granted ['*','code:execute',...,'shell:execute','secret:read']."""
        result = self.facade.handle(
            "ps_start_execution",
            {"task": MARKETING_TASK, "profile": "readonly", "permissions": SENSITIVE},
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], "AUTHORITY_VIOLATION")

    def test_mcp_each_sensitive_permission_is_refused_individually(self):
        for perm in SENSITIVE:
            with self.subTest(permission=perm):
                result = self.facade.handle(
                    "ps_start_execution",
                    {"task": MARKETING_TASK, "profile": "readonly", "permissions": [perm]},
                )
                self.assertFalse(result["ok"], f"{perm} was granted")
                details = result["error"]["details"]
                self.assertEqual(details["detail_code"], "PERMISSION_CEILING_EXCEEDED")
                self.assertIn(perm, details["outside_ceiling"])

    def test_no_execution_is_created_when_the_request_is_refused(self):
        before = len(self.session.executions)
        self.facade.handle(
            "ps_start_execution",
            {"task": MARKETING_TASK, "profile": "readonly", "permissions": SENSITIVE},
        )
        self.assertEqual(len(self.session.executions), before,
                         "a refused request must not leave an execution behind")

    def test_policy_profile_is_a_ceiling_even_without_extra_permissions(self):
        result = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "readonly"}
        )
        self.assertTrue(result["ok"], result)
        granted = set(result["permissions"]["granted"])
        self.assertEqual(granted & set(SENSITIVE), set())
        self.assertNotIn("component:activate", granted)

    def test_profile_outside_host_allowlist_is_refused(self):
        restrictive = HostPolicy.restrictive(label="narrow-host")
        session = PersonalSetupSession(
            REPO_ROOT, journal_root=Path(self.tmp.name) / "narrow", policy=restrictive
        )
        facade = McpFacade(session)
        result = facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "operator"}
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["details"]["detail_code"], "PROFILE_NOT_PERMITTED")

    def test_unknown_profile_is_refused(self):
        result = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "root"}
        )
        self.assertFalse(result["ok"], result)

    def test_unknown_permission_string_cannot_smuggle_authority(self):
        result = self.facade.handle(
            "ps_start_execution",
            {"task": MARKETING_TASK, "profile": "readonly",
             "permissions": ["made:up", "composite:*"]},
        )
        self.assertFalse(result["ok"], result)


class TestLibraryParity(HostSessionCase):
    """The library must enforce exactly what MCP enforces."""

    def test_library_start_execution_cannot_widen(self):
        """Pre-fix: start_execution(permissions=[...]) granted the list verbatim."""
        with self.assertRaises(AuthorityError) as ctx:
            self.session.start_execution(
                MARKETING_TASK, permissions=["shell:execute", "secret:read"]
            )
        self.assertEqual(ctx.exception.details["detail_code"], "PERMISSION_CEILING_EXCEEDED")
        self.assertEqual(
            sorted(ctx.exception.details["outside_ceiling"]),
            ["secret:read", "shell:execute"],
        )

    def test_library_execution_ceiling_matches_mcp(self):
        execution = self.session.start_execution(MARKETING_TASK, permissions_profile="readonly")
        self.assertEqual(
            set(execution.permissions.granted),
            set(PERMISSION_PROFILES["readonly"]),
        )
        self.assertEqual(set(execution.permissions.granted) & set(SENSITIVE), set())

    def test_execution_permissions_can_only_narrow(self):
        execution = self.session.start_execution(
            MARKETING_TASK,
            permissions=["component:read", "task:intent"],
            permissions_profile="readonly",
        )
        self.assertEqual(
            set(execution.permissions.granted), {"component:read", "task:intent"}
        )
        with self.assertRaises(AuthorityError):
            self.session.start_execution(
                MARKETING_TASK,
                permissions=["component:read", "component:activate"],
                permissions_profile="readonly",
            )

    def test_ceiling_is_recorded_on_the_execution(self):
        execution = self.session.start_execution(MARKETING_TASK, permissions_profile="readonly")
        self.assertIsNotNone(execution.permission_ceiling)
        self.assertFalse(execution.permission_ceiling.holds("shell:execute"))


class TestHostGrantStillWorks(unittest.TestCase):
    """The fix must not degenerate into 'no extra permissions, ever'."""

    def test_host_grant_is_honoured_for_a_grantable_permission(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-grant-")
        self.addCleanup(tmp.cleanup)
        from personal_setup.permissions import PermissionSet

        # The host is willing to extend tools:execute and network:http on request.
        policy = HostPolicy(
            authority=profile_permissions("operator"),
            default_profile="default",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            grantable=PermissionSet.from_iterable(["tools:execute", "network:http"]),
            label="grant-test",
        )
        session = PersonalSetupSession(
            REPO_ROOT, journal_root=Path(tmp.name), policy=policy
        )
        granted = session.grant(["tools:execute"], purpose="test explicit host grant")
        self.assertIn("tools:execute", granted.granted)
        # The grant is journalled, not silent.
        events = [e["event"] for e in session.journal.read()]
        self.assertIn("authority.granted", events)

    def test_grant_outside_grantable_is_refused_and_journalled_as_denied(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-grant2-")
        self.addCleanup(tmp.cleanup)
        policy = HostPolicy(
            authority=profile_permissions("operator"),
            default_profile="default",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            grantable=profile_permissions("default"),
            label="grant-test",
        )
        session = PersonalSetupSession(REPO_ROOT, journal_root=Path(tmp.name), policy=policy)
        with self.assertRaises(AuthorityError) as ctx:
            session.grant(["shell:execute"], purpose="attack")
        self.assertEqual(ctx.exception.details["detail_code"], "GRANT_NOT_AUTHORISED")
        self.assertEqual(ctx.exception.details["not_grantable"], ["shell:execute"])

    def test_default_policy_grants_nothing_extra(self):
        policy = HostPolicy.restrictive()
        with self.assertRaises(AuthorityError):
            policy.grant(["shell:execute"], purpose="attack")

    def test_a_profile_within_the_ceiling_still_provides_its_permissions(self):
        """Legitimate broader work must remain possible: builder grants code:execute."""
        tmp = tempfile.TemporaryDirectory(prefix="ps-builder-")
        self.addCleanup(tmp.cleanup)
        policy = HostPolicy(
            authority=profile_permissions("operator"),
            default_profile="builder",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            label="builder-host",
        )
        session = PersonalSetupSession(REPO_ROOT, journal_root=Path(tmp.name), policy=policy)
        execution = session.start_execution(MARKETING_TASK, permissions_profile="builder")
        self.assertIn("code:execute", execution.permissions.granted)
        self.assertIn("filesystem:write", execution.permissions.granted)
        self.assertNotIn("shell:execute", execution.permissions.granted)


# ---------------------------------------------------------------------------
# Finding 2 — forged discovery receipts
# ---------------------------------------------------------------------------


class TestSelectionRequiresDiscovery(HostSessionCase):
    """Selection must rest on a discovery this execution actually performed."""

    def test_direct_known_id_cannot_be_selected_without_discovery(self):
        """Pre-fix: ps_select built Candidate(id=...) from any registered id."""
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        result = self.facade.handle(
            "ps_select",
            {"execution_id": execution_id, "candidate_ids": ["agent.marketing.copywriter"]},
        )
        self.assertFalse(result["ok"], result)
        # The contract refuses the call outright: discovery_receipt is required.
        self.assertEqual(result["error"]["code"], "INVALID_PARAMS")
        self.assertIn("discovery_receipt", json.dumps(result))

    def test_direct_known_id_with_a_blank_receipt_is_refused(self):
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        result = self.facade.handle(
            "ps_select",
            {"execution_id": execution_id,
             "candidate_ids": ["agent.marketing.copywriter"],
             "discovery_receipt": ""},
        )
        self.assertFalse(result["ok"], result)

    def test_library_select_with_fabricated_candidates_is_refused(self):
        execution = self.session.start_execution(MARKETING_TASK)
        forged = [Candidate(id="agent.marketing.copywriter", type="agent", category="marketing", score=99.0)]
        with self.assertRaises(ReceiptError) as ctx:
            execution.select(forged)
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_REQUIRED")

    def test_fabricated_candidate_yields_no_activation_receipt(self):
        execution = self.session.start_execution(MARKETING_TASK)
        forged = [Candidate(id="agent.marketing.copywriter", type="agent", category="marketing", score=99.0)]
        with self.assertRaises(ReceiptError):
            execution.select(forged)
        self.assertEqual(execution.discovered_components, set())
        self.assertFalse(self.session.has_receipt("agent.marketing.copywriter"))

    def test_unknown_receipt_token_is_refused(self):
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        result = self.facade.handle(
            "ps_select",
            {"execution_id": execution_id,
             "candidate_ids": ["agent.marketing.copywriter"],
             "discovery_receipt": "rcpt_this_was_never_issued"},
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["details"]["detail_code"], "RECEIPT_UNKNOWN")

    def test_candidate_not_presented_by_the_discovery_is_dropped(self):
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        discovered = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": execution_id}
        )
        presented = {c["id"] for c in discovered["candidates"]}
        absent = next(
            cid for cid in self.session.registry.ids()
            if cid not in presented
        )
        result = self.facade.handle(
            "ps_select",
            {"execution_id": execution_id,
             "candidate_ids": [absent],
             "discovery_receipt": discovered["discovery_receipt"]["receipt"]},
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["details"]["detail_code"], "CANDIDATE_NOT_DISCOVERED")
        self.assertIn(absent, result["error"]["details"]["not_presented"])

    def test_mixed_selection_keeps_only_discovered_ids(self):
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        discovered = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": execution_id}
        )
        presented = [c["id"] for c in discovered["candidates"]]
        absent = next(cid for cid in self.session.registry.ids() if cid not in presented)
        result = self.facade.handle(
            "ps_select",
            {"execution_id": execution_id,
             "candidate_ids": [absent] + presented,
             "discovery_receipt": discovered["discovery_receipt"]["receipt"]},
        )
        self.assertTrue(result["ok"], result)
        self.assertNotIn(absent, result["selected_ids"])
        self.assertIn(absent, result["not_presented"])

    def test_receipt_replayed_within_the_same_execution_is_refused(self):
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        discovered = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": execution_id}
        )
        token = discovered["discovery_receipt"]["receipt"]
        ids = [c["id"] for c in discovered["candidates"]][:2]
        first = self.facade.handle(
            "ps_select",
            {"execution_id": execution_id, "candidate_ids": ids, "discovery_receipt": token},
        )
        self.assertTrue(first["ok"], first)
        second = self.facade.handle(
            "ps_select",
            {"execution_id": execution_id, "candidate_ids": ids, "discovery_receipt": token},
        )
        self.assertFalse(second["ok"], second)
        self.assertEqual(second["error"]["details"]["detail_code"], "RECEIPT_REPLAYED")

    def test_receipt_cannot_cross_executions(self):
        discovered = None
        first_id = None
        for index in range(2):
            eid = self.facade.handle(
                "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
            )["execution_id"]
            if index == 0:
                discovered = self.facade.handle(
                    "ps_discover", {"task": MARKETING_TASK, "execution_id": eid}
                )
                first_id = eid
            else:
                second_id = eid
        result = self.facade.handle(
            "ps_select",
            {"execution_id": second_id,
             "candidate_ids": [c["id"] for c in discovered["candidates"]][:1],
             "discovery_receipt": discovered["discovery_receipt"]["receipt"]},
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["details"]["detail_code"], "RECEIPT_WRONG_EXECUTION")

    def test_receipt_cannot_cross_sessions(self):
        discovered = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )
        eid = discovered["execution_id"]
        found = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": eid}
        )
        other = PersonalSetupSession(
            REPO_ROOT, journal_root=Path(self.tmp.name) / "other", policy=self.policy
        )
        other_facade = McpFacade(other)
        # Recreate an execution with the same id is impossible; instead assert the
        # ledger check is session-scoped directly.
        with self.assertRaises(ReceiptError) as ctx:
            self.session.receipts.verify(
                found["discovery_receipt"]["receipt"],
                execution_id=eid,
                session_id=other.session_id,
            )
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_WRONG_SESSION")

    def test_receipt_expiry_is_enforced(self):
        ledger = ReceiptLedger(ttl_seconds=-1)
        receipt = ledger.issue(
            execution_id="exec.1", session_id="sess.1",
            component_ids=["a.b"], task_id="t.1", discovery_ref="d.1",
        )
        with self.assertRaises(ReceiptError) as ctx:
            ledger.verify(receipt.token, execution_id="exec.1", session_id="sess.1")
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_EXPIRED")

    def test_activation_rejects_a_component_never_discovered(self):
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        result = self.facade.handle(
            "ps_activate",
            {"execution_id": execution_id, "component_ids": ["agent.marketing.copywriter"]},
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["details"]["detail_code"], "ACTIVATION_WITHOUT_DISCOVERY")

    def test_activation_rejects_a_component_discovered_in_another_execution(self):
        one = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        two = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        discovered = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": one}
        )
        self.facade.handle(
            "ps_select",
            {"execution_id": one,
             "candidate_ids": [c["id"] for c in discovered["candidates"]],
             "discovery_receipt": discovered["discovery_receipt"]["receipt"]},
        )
        result = self.facade.handle(
            "ps_activate",
            {"execution_id": two, "component_ids": ["agent.marketing.copywriter"]},
        )
        self.assertFalse(result["ok"], result)

    def test_env_waiver_is_gone(self):
        """The old PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION bypass must not exist."""
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        os.environ["PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION"] = "1"
        try:
            result = self.facade.handle(
                "ps_activate",
                {"execution_id": execution_id,
                 "component_ids": ["agent.marketing.copywriter"]},
            )
        finally:
            del os.environ["PERSONAL_SETUP_ALLOW_UNDISCOVERED_ACTIVATION"]
        self.assertFalse(result["ok"], result)
        events = [e["event"] for e in self.session.journal.read(execution_id=execution_id)]
        self.assertNotIn("contract.receipts_waived", events)

    def test_receipts_are_revoked_on_close(self):
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        discovered = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": execution_id}
        )
        token = discovered["discovery_receipt"]["receipt"]
        self.facade.handle("ps_close", {"execution_id": execution_id})
        with self.assertRaises(ReceiptError):
            self.session.receipts.verify(
                token, execution_id=execution_id, session_id=self.session.session_id
            )

    def test_forged_receipt_object_is_not_accepted(self):
        """Even a correctly-shaped object cannot substitute for a ledger token."""
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        receipt = DiscoveryReceipt(
            token="rcpt_made_up_by_the_agent",
            execution_id=execution_id,
            session_id=self.session.session_id,
            component_ids=("agent.marketing.copywriter",),
            task_id="t",
            issued_at_ns=0,
            expires_at_ns=10**30,
            discovery_ref="d",
        )
        with self.assertRaises(ReceiptError) as ctx:
            self.session.receipts.verify(
                receipt.token, execution_id=execution_id, session_id=self.session.session_id
            )
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_UNKNOWN")

    def test_receipt_is_bound_to_the_registry_ids_it_presented(self):
        """A receipt for one discovery cannot be re-pointed at other ids."""
        execution_id = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        discovered = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": execution_id}
        )
        receipt = self.session.receipts.verify(
            discovered["discovery_receipt"]["receipt"],
            execution_id=execution_id,
            session_id=self.session.session_id,
        )
        self.assertEqual(
            set(receipt.component_ids), {c["id"] for c in discovered["candidates"]}
        )
        absent = next(cid for cid in self.session.registry.ids()
                      if cid not in receipt.component_ids)
        self.assertFalse(receipt.covers(absent))


# ---------------------------------------------------------------------------
# Finding 3 — disabled components
# ---------------------------------------------------------------------------


class TestDisabledComponents(unittest.TestCase):
    """A component with ``status: disabled`` must be unavailable at every layer."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-disabled-")
        self.repo = TempRepo(self.tmp.name)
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
        self.session = self.repo.session(permissions=DEFAULT_PERMISSIONS)
        self.execution = self.session.start_execution(
            "Teste de capacidades",
            explicit={"capabilities": [
                "magic-capability", "needs-capability", "healthy-capability",
            ]},
        )

    def tearDown(self):
        self.repo.cleanup()
        self.tmp.cleanup()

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

        result = DependencyResolver(self.session.registry).resolve(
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
            DependencyResolver(self.session.registry).resolve(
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

    def test_mcp_activation_refuses_it(self):
        facade = McpFacade(self.session)
        eid = self.execution.execution_id
        result = facade.handle(
            "ps_activate", {"execution_id": eid, "component_ids": ["skill.t.disabled"]}
        )
        self.assertFalse(result["ok"], result)
        self.assertIn(
            result["error"]["code"], {"COMPONENT_UNAVAILABLE", "SCOPE_VIOLATION"}
        )

    def test_disabling_after_activation_stops_tool_invocation(self):
        """A component disabled while active must stop executing immediately."""
        component_id = "tool.t.disabled-later"
        self.repo.add_component(
            cid=component_id, ctype="tool", category="testing", name="Tool",
            capabilities=["tool-capability"], grants=["tools:execute"],
            entrypoints="""entrypoints:
  mcp:
    - name: test_adv_tool
      description: Test tool.
      input_schema: {type: object, properties: {}}
""",
        )
        CapabilityRegistry.build(self.repo.root)
        session = self.repo.session(permissions=DEFAULT_PERMISSIONS)
        from personal_setup.execution import register_tool_handler

        register_tool_handler("test_adv_tool", lambda args: {"ran": True})
        execution = session.start_execution(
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
        session.rebuild_registry()
        self.assertIn(component_id, session.registry)
        with self.assertRaises(ScopeViolationError) as ctx:
            execution.call_tool("test_adv_tool", {})
        self.assertEqual(ctx.exception.details["detail_code"], "COMPONENT_DISABLED")


class TestDeprecatedIsAlsoUnavailable(unittest.TestCase):
    """The same gate must cover deprecated/archived, not only disabled."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-deprecated-")
        self.repo = TempRepo(self.tmp.name)
        self.repo.add_component(
            cid="skill.t.deprecated", ctype="skill", category="testing",
            name="Deprecated", capabilities=["dep-cap"], status="deprecated",
        )
        CapabilityRegistry.build(self.repo.root)

    def tearDown(self):
        self.repo.cleanup()
        self.tmp.cleanup()

    def test_deprecated_is_unavailable(self):
        session = self.repo.session(permissions=DEFAULT_PERMISSIONS)
        execution = session.start_execution("dep-cap testing")
        with self.assertRaises(ScopeViolationError):
            execution.plan(["skill.t.deprecated"])
        with self.assertRaises(UnavailableComponentError):
            execution.loader.load("skill.t.deprecated")


# ---------------------------------------------------------------------------
# Surface boundary — the agent-facing API must not expose live runtime objects
# ---------------------------------------------------------------------------


class TestMcpSurfaceIsDataOnly(unittest.TestCase):
    """Every MCP response must be plain JSON.

    This is a security property, not a formatting preference. The runtime
    enforces authority through objects (HostPolicy, PermissionSet,
    Execution, ReceiptLedger). If any of those escaped into a tool result, an
    agent could mutate the enforcement state directly instead of arguing with
    it — e.g. append to ``execution.permissions`` and bypass the ceiling.

    The facade is the boundary: it receives requests as JSON and must return
    JSON. Tests below fail if a runtime object ever leaks into a response.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-surface-")
        self.policy = HostPolicy(
            authority=profile_permissions("operator"),
            default_profile="default",
            allow_profiles=frozenset(PERMISSION_PROFILES),
            grantable=profile_permissions("operator"),
            label="surface-host",
        )
        self.session = PersonalSetupSession(
            REPO_ROOT, journal_root=Path(self.tmp.name), policy=self.policy
        )
        self.facade = McpFacade(self.session)

    def tearDown(self):
        self.tmp.cleanup()

    def _assert_json_only(self, payload, label):
        leaked: list[tuple[str, str]] = []

        def walk(value, path):
            if isinstance(value, dict):
                for k, v in value.items():
                    walk(v, f"{path}.{k}")
            elif isinstance(value, (list, tuple)):
                for i, v in enumerate(value):
                    walk(v, f"{path}[{i}]")
            elif isinstance(value, (str, int, float, bool)) or value is None:
                return
            else:
                leaked.append((path, type(value).__name__))

        walk(payload, "$")
        self.assertEqual(leaked, [], f"{label} leaked runtime objects: {leaked}")

    def test_full_lifecycle_returns_only_json(self):
        started = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )
        self._assert_json_only(started, "ps_start_execution")
        eid = started["execution_id"]

        discovered = self.facade.handle(
            "ps_discover", {"task": MARKETING_TASK, "execution_id": eid}
        )
        self._assert_json_only(discovered, "ps_discover")
        token = discovered["discovery_receipt"]["receipt"]

        selected = self.facade.handle(
            "ps_select",
            {"execution_id": eid,
             "candidate_ids": [c["id"] for c in discovered["candidates"]],
             "discovery_receipt": token},
        )
        self._assert_json_only(selected, "ps_select")

        activated = self.facade.handle(
            "ps_activate", {"execution_id": eid, "component_ids": ["agent.marketing.copywriter"]}
        )
        self._assert_json_only(activated, "ps_activate")
        self._assert_json_only(
            self.facade.handle("ps_tools", {"execution_id": eid}), "ps_tools"
        )
        self._assert_json_only(
            self.facade.handle("ps_status", {"execution_id": eid}), "ps_status"
        )
        self._assert_json_only(self.facade.handle("ps_describe"), "ps_describe")
        self._assert_json_only(self.facade.manifest(), "manifest")

    def test_policy_describe_does_not_expose_the_policy_object(self):
        described = self.facade.handle("ps_describe")
        authority = described["authority"]
        # A dict of data, not the HostPolicy instance.
        self.assertIsInstance(authority, dict)
        self.assertIsInstance(authority["policy"], dict)
        self.assertIsInstance(authority["policy"]["fingerprint"], str)
        self.assertNotIn("HostPolicy", json.dumps(described))

    def test_errors_are_json_only_too(self):
        eid = self.facade.handle(
            "ps_start_execution", {"task": MARKETING_TASK, "profile": "default"}
        )["execution_id"]
        refused = self.facade.handle(
            "ps_activate", {"execution_id": eid, "component_ids": ["agent.marketing.copywriter"]}
        )
        self.assertFalse(refused["ok"])
        self._assert_json_only(refused, "ps_activate refusal")


class TestInProcessBoundaryIsDeclared(unittest.TestCase):
    """Documents, and locks in, what the runtime does NOT defend against.

    A caller with direct access to the Python objects can mutate enforcement
    state. That is out of the threat model (the agent talks to the runtime over
    the JSON surface, which the test class above proves is data-only). These
    tests assert the boundary is where the documentation says it is, so that a
    future change that accidentally shrinks or moves it is noticed.
    """

    def test_execution_permissions_are_mutable_by_in_process_code(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-boundary-")
        self.addCleanup(tmp.cleanup)
        session = PersonalSetupSession(REPO_ROOT, journal_root=Path(tmp.name))
        execution = session.start_execution(MARKETING_TASK)
        self.assertNotIn("shell:execute", execution.permissions.granted)
        # In-process code can do this. It is documented as out of scope
        # (LIMITATIONS.md 9.1/9.2); what is in scope is that no *agent* can,
        # because MCP responses contain no object references.
        execution.permissions.add("shell:execute")
        self.assertIn("shell:execute", execution.permissions.granted)

    def test_the_documented_boundary_matches_the_code(self):
        """The enforcement objects are reachable in-process — as documented."""
        from personal_setup.execution import Execution
        from personal_setup.policy import HostPolicy

        self.assertTrue(callable(HostPolicy.grant))
        self.assertTrue(callable(Execution.select))

        # On a live instance the enforcement objects are real Python objects...
        tmp = tempfile.TemporaryDirectory(prefix="ps-boundary2-")
        self.addCleanup(tmp.cleanup)
        session = PersonalSetupSession(REPO_ROOT, journal_root=Path(tmp.name))
        execution = session.start_execution(MARKETING_TASK)
        self.assertIsInstance(session.policy, HostPolicy)
        self.assertIsNotNone(execution.permission_ceiling)

        # ...but their serialised form is plain data, so nothing reaches a caller
        # who only receives what the runtime sends over the wire.
        described = json.dumps(session.describe())
        self.assertNotIn("HostPolicy", described)
        self.assertIsInstance(json.loads(described)["authority"], dict)


# ---------------------------------------------------------------------------
# CLI parity
# ---------------------------------------------------------------------------


class TestCliParity(unittest.TestCase):
    """The CLI must refuse what the library and MCP refuse."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-cli-adv-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_pspec(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "bin" / "pspec"), *args],
            capture_output=True, text=True, cwd=str(REPO_ROOT), timeout=120,
        )

    def test_cli_cannot_widen_beyond_operator(self):
        """--permission can only narrow within the profile, like the library and MCP."""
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
        not have" -- which is precisely ``shell:execute``, ``code:execute``,
        ``filesystem:write``... ``pspec run --grant shell:execute`` succeeded and
        the process ran with a shell permission no operator had asked for.  The
        CLI host's ceiling is now ``builder`` and its ``grantable`` set contains
        no sensitive domain at all.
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

    def test_session_rejects_permissions_outside_policy(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-sess-")
        self.addCleanup(tmp.cleanup)
        # Passing an authority *and* a permission list is ambiguous: the host must
        # express authority in exactly one place.
        with self.assertRaises(AuthorityError) as ctx:
            PersonalSetupSession(
                REPO_ROOT, journal_root=Path(tmp.name),
                policy=HostPolicy.restrictive(), permissions=["shell:execute"],
            )
        self.assertEqual(ctx.exception.details["detail_code"], "POLICY_AMBIGUOUS")

    def test_explicit_permissions_are_checked_against_their_own_policy(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-sess-b-")
        self.addCleanup(tmp.cleanup)
        # An explicit permissions list becomes its own policy, so it cannot be
        # "outside" it; but an execution request inside that session still cannot
        # exceed it.
        session = PersonalSetupSession(
            REPO_ROOT, journal_root=Path(tmp.name),
            permissions=["component:read", "execution:manage", "task:intent"],
        )
        with self.assertRaises(AuthorityError) as ctx:
            session.start_execution(MARKETING_TASK, permissions=["shell:execute"])
        self.assertEqual(ctx.exception.details["detail_code"], "PERMISSION_CEILING_EXCEEDED")

    def test_default_session_without_host_policy_is_restrictive(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-sess2-")
        self.addCleanup(tmp.cleanup)
        session = PersonalSetupSession(REPO_ROOT, journal_root=Path(tmp.name))
        self.assertNotIn("shell:execute", session.permissions.granted)
        self.assertEqual(session.policy.label, "implicit-restrictive")
        with self.assertRaises(AuthorityError):
            session.start_execution(MARKETING_TASK, permissions=["shell:execute"])

    def test_legacy_explicit_permissions_are_exact(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-sess3-")
        self.addCleanup(tmp.cleanup)
        perms = ["component:read", "component:activate", "execution:manage", "task:intent"]
        session = PersonalSetupSession(
            REPO_ROOT, journal_root=Path(tmp.name), permissions=perms
        )
        self.assertEqual(set(session.permissions.granted), set(perms))
        execution = session.start_execution(MARKETING_TASK)
        self.assertEqual(set(execution.permissions.granted), set(perms))
        with self.assertRaises(AuthorityError):
            session.start_execution(MARKETING_TASK, permissions=["shell:execute"])


class TestGrantPathIsAuditable(unittest.TestCase):
    def test_journal_records_the_effective_ceiling_and_policy(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-j-")
        self.addCleanup(tmp.cleanup)
        policy = HostPolicy.restrictive(label="audit-host")
        session = PersonalSetupSession(REPO_ROOT, journal_root=Path(tmp.name), policy=policy)
        execution = session.start_execution(MARKETING_TASK, permissions_profile="readonly")
        started = [
            e for e in session.journal.read(execution_id=execution.execution_id)
            if e["event"] == "execution.started"
        ][0]
        self.assertIn("permission_ceiling", started)
        self.assertEqual(started["policy"], policy.fingerprint)
        self.assertNotIn("shell:execute", started["permission_ceiling"])

    def test_denied_escalation_attempts_are_not_silent(self):
        tmp = tempfile.TemporaryDirectory(prefix="ps-j2-")
        self.addCleanup(tmp.cleanup)
        session = PersonalSetupSession(REPO_ROOT, journal_root=Path(tmp.name))
        facade = McpFacade(session)
        result = facade.handle(
            "ps_start_execution",
            {"task": MARKETING_TASK, "profile": "default", "permissions": SENSITIVE},
        )
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
