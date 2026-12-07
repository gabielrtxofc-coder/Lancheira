"""MCP selection must use discovery metadata, never metadata supplied by the agent.

Second independent audit, complementary finding: ``McpFacade.ps_select`` rebuilt
its candidates from bare ids —

    Candidate(id=cid, type="", category="", score=0.0, reasons=[])

— which discarded everything discovery had computed. Consequences, all
reproduced against ``e30a367`` before the fix:

  * type filters returned nothing (every candidate had ``type=""``);
  * category filters returned everything (including every candidate, since
    ``category=""`` never matched);
  * original scores were lost, so the relevance floor collapsed
    (``top_score == 0`` disabled it entirely) and five components were selected
    where the library selected three;
  * ``category_only_damped`` reasons were discarded, so weak
    category-only matches were no longer rejected.

The fix stores the full discovery payload in the receipt ledger
(``ReceiptLedger.issue(candidates=...)``) and makes ``Execution.select`` read
type/category/score/reasons exclusively from there. The agent names ids; the
runtime describes them.

These tests use a purpose-built temporary repository so the scores, types and
weak-match reasons are controlled rather than incidental to the shipped
registry.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from support import REPO_ROOT, TempRepo

from personal_setup.discovery import Candidate
from personal_setup.errors import ReceiptError
from personal_setup.mcp import McpFacade
from personal_setup.permissions import PermissionSet
from personal_setup.policy import HostPolicy, profile_permissions, ReceiptLedger
from personal_setup.registry import CapabilityRegistry
from personal_setup.session import PersonalSetupSession

TASK = "teste de capacidades"

#: Capabilities the task below will be analysed against.  The discovery scores
#: are then deterministic: matching capabilities raise the score, tag + category
#: alone produce the damped "category only" weak match.
CAPABILITIES = ["alpha-skill", "beta-workflow", "gamma-tool"]
CATEGORIES = ["testing"]


class McpSelectionMetadataCase(unittest.TestCase):
    """Temporary repository with one component of each kind, plus weak matches."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-mcp-meta-")
        self.repo = TempRepo(self.tmp.name)
        # Strong matches: each names one of the task capabilities explicitly.
        self.repo.add_component(
            cid="skill.t.alpha", ctype="skill", category="testing",
            name="Alpha Skill", capabilities=["alpha-skill"], tags=["testing"],
        )
        self.repo.add_component(
            cid="workflow.t.beta", ctype="workflow", category="testing",
            name="Beta Workflow", capabilities=["beta-workflow"], tags=["testing"],
        )
        self.repo.add_component(
            cid="tool.t.gamma", ctype="tool", category="testing",
            name="Gamma Tool", capabilities=["gamma-tool"], tags=["testing"],
        )
        # Weak matches: category + tag only, no capability. These are what the
        # "category_only_damped" reason exists to keep out of automatic selection.
        self.repo.add_component(
            cid="rule.t.weak", ctype="rule", category="testing",
            name="Weak Rule", capabilities=["unrelated-capability"], tags=["testing"],
        )
        self.repo.add_component(
            cid="agent.t.weak", ctype="agent", category="testing",
            name="Weak Agent", capabilities=["another-unrelated"], tags=["testing"],
        )
        CapabilityRegistry.build(self.repo.root)
        self.session = self.repo.session()
        self.facade = McpFacade(self.session)

    def tearDown(self):
        self.repo.cleanup()
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------

    def _start(self, profile: str = "default") -> str:
        result = self.facade.handle(
            "ps_start_execution", {"task": TASK, "profile": profile}
        )
        self.assertTrue(result["ok"], result)
        return result["execution_id"]

    def _discover(self, execution_id: str) -> dict:
        result = self.facade.handle(
            "ps_discover",
            {"task": TASK, "execution_id": execution_id,
             "capabilities": CAPABILITIES, "categories": CATEGORIES},
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["candidates"], result)
        return result

    def _select(self, execution_id: str, discovered: dict, **extra) -> dict:
        params = {
            "execution_id": execution_id,
            "candidate_ids": [c["id"] for c in discovered["candidates"]],
            "discovery_receipt": discovered["discovery_receipt"]["receipt"],
        }
        params.update(extra)
        return self.facade.handle("ps_select", params)

    def _selected(self, payload: dict) -> list[dict]:
        return payload["selection"]["selected"]


class TestTypeFilter(McpSelectionMetadataCase):
    def test_type_filter_selects_only_that_type(self):
        """Pre-fix: every candidate had type="" so the filter matched nothing."""
        eid = self._start()
        discovered = self._discover(eid)

        skills = self._select(eid, discovered, types=["skill"])
        self.assertTrue(skills["ok"], skills)
        ids = [s["id"] for s in self._selected(skills)]
        self.assertEqual(ids, ["skill.t.alpha"])
        self.assertTrue(all(s["type"] == "skill" for s in self._selected(skills)))

    def test_type_filter_for_each_component_kind(self):
        for ctype, expected in (
            ("skill", "skill.t.alpha"),
            ("workflow", "workflow.t.beta"),
            ("tool", "tool.t.gamma"),
        ):
            with self.subTest(type=ctype):
                eid = self._start()
                discovered = self._discover(eid)
                result = self._select(eid, discovered, types=[ctype])
                self.assertTrue(result["ok"], result)
                ids = [s["id"] for s in self._selected(result)]
                self.assertEqual(ids, [expected])

    def test_type_filter_returns_empty_for_absent_type(self):
        eid = self._start()
        discovered = self._discover(eid)
        result = self._select(eid, discovered, types=["rule"])
        # rule.t.weak exists, but it is a category-only weak match, so it must
        # not appear as an automatic pick even when its type is requested.
        self.assertTrue(result["ok"], result)
        self.assertEqual([s["id"] for s in self._selected(result)], [])


class TestCategoryFilter(McpSelectionMetadataCase):
    def test_category_filter_accepts_the_real_category(self):
        eid = self._start()
        discovered = self._discover(eid)
        result = self._select(eid, discovered, categories=["testing"])
        self.assertTrue(result["ok"], result)
        self.assertTrue(self._selected(result))
        self.assertTrue(
            all(s["category"] == "testing" for s in self._selected(result))
        )

    def test_category_filter_excludes_other_categories(self):
        """A category nobody has must select nothing (pre-fix: matched all)."""
        eid = self._start()
        discovered = self._discover(eid)
        result = self._select(eid, discovered, categories=["no-such-category"])
        self.assertTrue(result["ok"], result)
        self.assertEqual([s["id"] for s in self._selected(result)], [])

    def test_category_filter_uses_discovery_category_not_the_registry_alone(self):
        """The filter runs over discovery candidates, not over every component."""
        eid = self._start()
        discovered = self._discover(eid)
        result = self._select(eid, discovered, categories=["testing"])
        self.assertTrue(result["ok"], result)
        discovered_ids = {c["id"] for c in discovered["candidates"]}
        self.assertTrue(
            {s["id"] for s in self._selected(result)} <= discovered_ids
        )


class TestScoresArePreserved(McpSelectionMetadataCase):
    def test_selected_scores_equal_discovery_scores(self):
        """Pre-fix: every score in the output was 0.0."""
        eid = self._start()
        discovered = self._discover(eid)
        truth = {c["id"]: c["score"] for c in discovered["candidates"]}
        result = self._select(eid, discovered)
        self.assertTrue(result["ok"], result)
        selected = self._selected(result)
        self.assertTrue(selected)
        for entry in selected:
            self.assertEqual(entry["score"], truth[entry["id"]], entry["id"])
        self.assertNotEqual(truth[selected[0]["id"]], 0.0)

    def test_selected_reasons_equal_discovery_reasons(self):
        eid = self._start()
        discovered = self._discover(eid)
        truth = {c["id"]: c["reasons"] for c in discovered["candidates"]}
        result = self._select(eid, discovered)
        self.assertTrue(result["ok"], result)
        for entry in self._selected(result):
            self.assertEqual(entry["reasons"], truth[entry["id"]], entry["id"])
            self.assertTrue(entry["reasons"], entry["id"])

    def test_relevance_floor_operates_on_real_scores(self):
        """The floor is `top_score * ratio`; with score=0.0 it could never fire."""
        eid = self._start()
        discovered = self._discover(eid)
        strongest = max(c["score"] for c in discovered["candidates"])
        self.assertGreater(strongest, 0.0)
        # A zero-weight candidate must be filtered by the floor, not by the
        # weak-match rule, and the floor must be derived from the real maximum.
        flat = Candidate("skill.t.alpha", "skill", "testing", 0.0, [], {})
        execution = self.session.get_execution(eid)
        # A fresh discovery in this execution supplies the trusted payload; the
        # flat candidate only *names* an id. Its score=0.0 must be discarded and
        # the real score used, which is above the floor -- so it is selected with
        # its real score, proving the floor was computed from real metadata.
        found = execution.discover(
            text=TASK,
            explicit={"capabilities": CAPABILITIES, "categories": CATEGORIES},
        )
        result = execution.select(
            [flat], discovery_receipt=found.discovery_receipt_token
        )
        entry = {s["id"]: s for s in result.selected}.get("skill.t.alpha")
        self.assertIsNotNone(entry, result.rejected)
        self.assertGreater(entry["score"], 0.0)
        self.assertNotEqual(entry["score"], 0.0)

    def test_a_zero_weight_candidate_is_removed_by_the_floor(self):
        """With a real payload, a genuinely below-floor candidate is rejected."""
        from personal_setup.discovery import select

        eid = self._start()
        self._discover(eid)
        execution = self.session.get_execution(eid)
        # Craft a candidate set where the low score is real (0.1 vs top 8.0),
        # bypassing discovery to isolate the floor behaviour.
        low = [
            Candidate("skill.t.alpha", "skill", "testing", 8.0, ["capability:alpha-skill"], {}),
            Candidate("rule.t.weak", "rule", "testing", 0.1, [], {}),
        ]
        result = select(
            self.session.registry, low, permissions=execution.permissions
        )
        rejected = {r["id"]: r for r in result.rejected}
        self.assertEqual(rejected["rule.t.weak"]["reason"], "below_relevance_threshold")
        self.assertGreater(rejected["rule.t.weak"]["floor"], 0.0)


class TestWeakMatchesStillRejected(McpSelectionMetadataCase):
    def test_category_only_matches_are_not_auto_selected(self):
        """Pre-fix: reasons=[] erased "category_only_damped" from every candidate."""
        eid = self._start()
        discovered = self._discover(eid)
        weak_ids = {
            c["id"] for c in discovered["candidates"]
            if "category_only_damped" in c["reasons"]
        }
        self.assertTrue(weak_ids, "fixture must produce weak matches")
        result = self._select(eid, discovered)
        self.assertTrue(result["ok"], result)
        selected_ids = {s["id"] for s in self._selected(result)}
        self.assertEqual(selected_ids & weak_ids, set(), result["selection"])
        rejected = {r["id"]: r for r in result["selection"]["rejected"]}
        for weak in weak_ids:
            self.assertIn(weak, rejected)
            self.assertIn(
                rejected[weak]["reason"],
                {"below_relevance_threshold", "weak_match_category_only"},
            )

    def test_mcp_selection_matches_library_selection(self):
        """The same discovery must produce the same selection on both paths."""
        eid = self._start()
        discovered = self._discover(eid)
        via_mcp = self._select(eid, discovered)
        self.assertTrue(via_mcp["ok"], via_mcp)
        mcp_ids = [s["id"] for s in self._selected(via_mcp)]

        # Library path: same session, fresh execution, same discovery semantics.
        execution = self.session.start_execution(
            TASK, explicit={"capabilities": CAPABILITIES, "categories": CATEGORIES}
        )
        found = execution.discover()
        selection = execution.select(found)
        library_ids = [s["id"] for s in selection.selected]
        execution.close()
        self.assertEqual(mcp_ids, library_ids)


class TestAgentCannotSupplyMetadata(McpSelectionMetadataCase):
    """The receipt's payload wins over anything the agent sends."""

    def _candidates_from(self, discovered: dict) -> list[dict]:
        return discovered["candidates"]

    def test_inflated_score_is_ignored(self):
        eid = self._start()
        discovered = self._discover(eid)
        token = discovered["discovery_receipt"]["receipt"]
        weak = next(
            c for c in discovered["candidates"]
            if c["score"] < max(x["score"] for x in discovered["candidates"])
        )
        # The agent sends the weak component with a fabricated high score and no
        # damped reason. It must still be rejected, at its real score.
        execution = self.session.get_execution(eid)
        forged = [Candidate(weak["id"], weak["type"], weak["category"], 999.0, [], {})]
        result = execution.select(forged, discovery_receipt=token)
        self.assertNotIn(weak["id"], [s["id"] for s in result.selected])
        rejected = {r["id"]: r for r in result.rejected}[weak["id"]]
        self.assertEqual(rejected["score"], weak["score"])

    def test_false_type_cannot_pass_a_type_filter(self):
        eid = self._start()
        discovered = self._discover(eid)
        token = discovered["discovery_receipt"]["receipt"]
        execution = self.session.get_execution(eid)
        agent = next(c for c in discovered["candidates"] if c["type"] == "agent")
        # Claim it is a skill; the filter asks for skills.
        forged = [Candidate(agent["id"], "skill", agent["category"], agent["score"],
                            agent["reasons"], {})]
        result = execution.select(forged, discovery_receipt=token, types=["skill"])
        self.assertNotIn(agent["id"], [s["id"] for s in result.selected])

    def test_false_category_cannot_pass_a_category_filter(self):
        eid = self._start()
        discovered = self._discover(eid)
        token = discovered["discovery_receipt"]["receipt"]
        execution = self.session.get_execution(eid)
        target = next(c for c in discovered["candidates"] if c["type"] == "skill")
        forged = [Candidate(target["id"], target["type"], "not-a-real-category",
                            target["score"], target["reasons"], {})]
        result = execution.select(
            forged, discovery_receipt=token, categories=["not-a-real-category"]
        )
        self.assertNotIn(target["id"], [s["id"] for s in result.selected])

    def test_metadata_argument_is_rejected_by_the_contract(self):
        """The MCP schema has no place to put metadata: additionalProperties False."""
        eid = self._start()
        discovered = self._discover(eid)
        result = self.facade.handle(
            "ps_select",
            {
                "execution_id": eid,
                "candidate_ids": [discovered["candidates"][0]["id"]],
                "discovery_receipt": discovered["discovery_receipt"]["receipt"],
                "candidates": [{"id": "x", "score": 999}],
            },
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], "INVALID_PARAMS")

    def test_mutating_the_clients_candidates_after_discovery_has_no_effect(self):
        """The receipt's payload was copied at issue time, not referenced."""
        eid = self._start()
        discovered = self._discover(eid)
        token = discovered["discovery_receipt"]["receipt"]
        execution = self.session.get_execution(eid)
        truth = {c["id"]: c["score"] for c in discovered["candidates"]}
        # Mutate the discovery result the caller still holds.
        for cand in discovered["candidates"]:
            cand["score"] = 999.0
            cand["reasons"] = ["fabricated"]
        result = execution.select(
            None,
            requested=[c["id"] for c in discovered["candidates"]],
            discovery_receipt=token,
        )
        self.assertTrue(result.selected)
        for entry in result.selected:
            self.assertEqual(entry["score"], truth[entry["id"]])
            self.assertNotEqual(entry["score"], 999.0)
            self.assertNotIn("fabricated", entry["reasons"])


class TestReceiptIntegrityIsPreserved(McpSelectionMetadataCase):
    """The metadata fix must not weaken the receipt guarantees."""

    def test_selection_still_requires_a_receipt(self):
        eid = self._start()
        self._discover(eid)
        result = self.facade.handle(
            "ps_select",
            {"execution_id": eid, "candidate_ids": ["skill.t.alpha"]},
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], "INVALID_PARAMS")
        self.assertIn("discovery_receipt", json.dumps(result))

    def test_undeclared_component_still_cannot_be_selected(self):
        eid = self._start()
        discovered = self._discover(eid)
        result = self.facade.handle(
            "ps_select",
            {
                "execution_id": eid,
                "candidate_ids": ["skill.t.alpha", "workflow.engineering.bug-repair"],
                "discovery_receipt": discovered["discovery_receipt"]["receipt"],
            },
        )
        # The undeclared id is reported and dropped; the legitimate one proceeds.
        self.assertTrue(result["ok"], result)
        self.assertIn("workflow.engineering.bug-repair", result["not_presented"])
        self.assertNotIn(
            "workflow.engineering.bug-repair", result["selected_ids"]
        )

    def test_a_selection_of_only_undeclared_ids_is_refused(self):
        eid = self._start()
        discovered = self._discover(eid)
        result = self.facade.handle(
            "ps_select",
            {
                "execution_id": eid,
                "candidate_ids": ["workflow.engineering.bug-repair"],
                "discovery_receipt": discovered["discovery_receipt"]["receipt"],
            },
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(
            result["error"]["details"]["detail_code"], "CANDIDATE_NOT_DISCOVERED"
        )

    def test_forged_receipt_is_still_refused(self):
        eid = self._start()
        self._discover(eid)
        result = self.facade.handle(
            "ps_select",
            {"execution_id": eid, "candidate_ids": ["skill.t.alpha"],
             "discovery_receipt": "rcpt_forged_by_the_agent"},
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["details"]["detail_code"], "RECEIPT_UNKNOWN")

    def test_receipt_still_single_use(self):
        eid = self._start()
        discovered = self._discover(eid)
        token = discovered["discovery_receipt"]["receipt"]
        ids = [c["id"] for c in discovered["candidates"]]
        first = self.facade.handle(
            "ps_select",
            {"execution_id": eid, "candidate_ids": ids, "discovery_receipt": token},
        )
        self.assertTrue(first["ok"], first)
        second = self.facade.handle(
            "ps_select",
            {"execution_id": eid, "candidate_ids": ids, "discovery_receipt": token},
        )
        self.assertFalse(second["ok"], second)
        self.assertEqual(second["error"]["details"]["detail_code"], "RECEIPT_REPLAYED")

    def test_receipt_still_scoped_to_one_execution(self):
        one = self._start()
        two = self._start()
        discovered = self._discover(one)
        result = self.facade.handle(
            "ps_select",
            {
                "execution_id": two,
                "candidate_ids": [discovered["candidates"][0]["id"]],
                "discovery_receipt": discovered["discovery_receipt"]["receipt"],
            },
        )
        self.assertFalse(result["ok"], result)
        self.assertEqual(
            result["error"]["details"]["detail_code"], "RECEIPT_WRONG_EXECUTION"
        )

    def test_payload_is_dropped_on_consumption(self):
        """After a selection there is nothing left for a replayed payload to do."""
        eid = self._start()
        discovered = self._discover(eid)
        token = discovered["discovery_receipt"]["receipt"]
        self.assertTrue(self.session.receipts.candidates(token))
        self._select(eid, discovered)
        self.assertEqual(self.session.receipts.candidates(token), [])

    def test_payload_is_dropped_when_the_execution_closes(self):
        eid = self._start()
        discovered = self._discover(eid)
        token = discovered["discovery_receipt"]["receipt"]
        self.assertTrue(self.session.receipts.candidates(token))
        self.facade.handle("ps_close", {"execution_id": eid})
        self.assertEqual(self.session.receipts.candidates(token), [])

    def test_receipt_without_payload_fails_closed(self):
        """A receipt minted without a payload must not degrade to bare ids."""
        eid = self._start()
        execution = self.session.get_execution(eid)
        receipt = self.session.receipts.issue(
            execution_id=eid,
            session_id=self.session.session_id,
            component_ids=["skill.t.alpha"],
            task_id="manual",
            discovery_ref="manual",
            candidates=None,
        )
        with self.assertRaises(ReceiptError) as ctx:
            execution.select(None, requested=["skill.t.alpha"],
                             discovery_receipt=receipt.token)
        self.assertEqual(ctx.exception.details["detail_code"], "RECEIPT_NO_PAYLOAD")


class TestLedgerPayloadSemantics(unittest.TestCase):
    """Unit-level guarantees of the payload store."""

    def test_payload_is_copied_not_referenced(self):
        ledger = ReceiptLedger()
        original = [Candidate("a.b", "skill", "x", 5.0, ["r"], {"k": "v"})]
        receipt = ledger.issue(
            execution_id="e", session_id="s", component_ids=["a.b"],
            task_id="t", discovery_ref="d", candidates=original,
        )
        original[0].score = 999.0
        original[0].reasons.append("tampered")
        stored = ledger.candidates(receipt.token)[0]
        self.assertEqual(stored.score, 5.0)
        self.assertEqual(stored.reasons, ["r"])

    def test_returned_payload_cannot_mutate_the_store(self):
        ledger = ReceiptLedger()
        receipt = ledger.issue(
            execution_id="e", session_id="s", component_ids=["a.b"],
            task_id="t", discovery_ref="d",
            candidates=[Candidate("a.b", "skill", "x", 5.0, ["r"], {})],
        )
        first = ledger.candidates(receipt.token)[0]
        first.score = 999.0
        first.reasons.append("tampered")
        second = ledger.candidates(receipt.token)[0]
        self.assertEqual(second.score, 5.0)
        self.assertEqual(second.reasons, ["r"])

    def test_payload_never_exceeds_presented_ids(self):
        ledger = ReceiptLedger()
        receipt = ledger.issue(
            execution_id="e", session_id="s",
            component_ids=["a.b"],
            task_id="t", discovery_ref="d",
            candidates=[Candidate("a.b", "skill", "x", 1.0, [], {})],
        )
        self.assertEqual(receipt.component_ids, ("a.b",))
        self.assertEqual([c.id for c in ledger.candidates(receipt.token)], ["a.b"])

    def test_unknown_token_has_no_candidates(self):
        self.assertEqual(ReceiptLedger().candidates("rcpt_never_issued"), [])


class TestRequestedSubsetSemantics(unittest.TestCase):
    """``requested=`` filters; ``ids=`` pins. The difference is deliberate."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ps-subset-")
        self.addCleanup(self.tmp.cleanup)
        self.candidates = [
            Candidate("agent.marketing.copywriter", "agent", "marketing", 13.5,
                      ["capability:copywriting"], {}),
            Candidate("skill.marketing.market-research", "skill", "marketing", 1.4,
                      ["category_only_damped"], {}),
        ]

    def test_requested_keeps_filters(self):
        from personal_setup.discovery import select

        registry = CapabilityRegistry.build(REPO_ROOT)
        perms = PermissionSet.from_iterable(
            ["component:read", "component:activate", "execution:manage", "task:intent"]
        )
        result = select(
            registry, self.candidates, permissions=perms,
            requested=["skill.marketing.market-research"],
        )
        self.assertEqual([s["id"] for s in result.selected], [],
                         "a weak match must not become selectable by naming it")
        self.assertTrue(result.rejected)

    def test_ids_pin_overrides_the_weak_match_rule_but_not_hard_gates(self):
        from personal_setup.discovery import select

        registry = CapabilityRegistry.build(REPO_ROOT)
        perms = PermissionSet.from_iterable(
            ["component:read", "component:activate", "execution:manage", "task:intent"]
        )
        result = select(
            registry, self.candidates, permissions=perms,
            ids=["skill.marketing.market-research"],
        )
        self.assertEqual(
            [s["id"] for s in result.selected], ["skill.marketing.market-research"]
        )

    def test_ids_and_requested_together_is_rejected(self):
        from personal_setup.discovery import select
        from personal_setup.errors import PersonalSetupError

        registry = CapabilityRegistry.build(REPO_ROOT)
        perms = PermissionSet.from_iterable(["component:read"])
        with self.assertRaises(PersonalSetupError) as ctx:
            select(registry, self.candidates, permissions=perms,
                   ids=["a"], requested=["b"])
        self.assertEqual(
            ctx.exception.details["detail_code"], "SELECTION_MODE_AMBIGUOUS"
        )

    def test_requested_unknown_id_is_reported_not_selected(self):
        from personal_setup.discovery import select

        registry = CapabilityRegistry.build(REPO_ROOT)
        perms = PermissionSet.from_iterable(
            ["component:read", "component:activate", "execution:manage", "task:intent"]
        )
        result = select(
            registry, self.candidates, permissions=perms,
            requested=["agent.marketing.copywriter", "not.a.real.component"],
        )
        self.assertEqual([s["id"] for s in result.selected],
                         ["agent.marketing.copywriter"])
        self.assertIn(
            {"id": "not.a.real.component", "reason": "not_in_discovery"},
            result.rejected,
        )


if __name__ == "__main__":
    unittest.main()
