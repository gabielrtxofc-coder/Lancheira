"""Discovery and selection: metadata-only, explainable, permission-aware."""

from __future__ import annotations

import time
import unittest

from support import REPO_ROOT, RealRepoSession

from personal_setup.discovery import discover, score_component, select


def rejected_ids_with_missing(result) -> set[str]:
    return {r["id"] for r in result.rejected if r["reason"] == "missing_permissions"}
from personal_setup.registry import CapabilityRegistry, compact_view
from personal_setup.task import HeuristicTaskAnalyzer, TaskSpec

MARKETING_TASK = "Desenvolva uma campanha de anúncios para um produto digital."
ENGINEERING_TASK = "Analise e corrija um erro de código no módulo de pagamento. Traceback anexo."
RESEARCH_TASK = "Pesquise o público-alvo do produto e situe os concorrentes."


class TestTaskAnalysis(unittest.TestCase):
    def setUp(self):
        self.analyzer = HeuristicTaskAnalyzer()

    def test_marketing_intent(self):
        spec = self.analyzer.analyze(MARKETING_TASK)
        self.assertIn("marketing", spec.categories)
        self.assertIn("create", spec.intents)
        self.assertIn("advertising", spec.capabilities)

    def test_engineering_intent(self):
        spec = self.analyzer.analyze(ENGINEERING_TASK)
        self.assertIn("engineering", spec.categories)
        self.assertIn("fix", spec.intents)
        self.assertIn("debugging", spec.capabilities)

    def test_explicit_requirements_are_merged(self):
        spec = self.analyzer.analyze(MARKETING_TASK, {"capabilities": ["seo"]})
        self.assertIn("seo", spec.capabilities)
        self.assertIn("advertising", spec.capabilities)

    def test_task_id_is_deterministic(self):
        first = self.analyzer.analyze(MARKETING_TASK).task_id
        second = self.analyzer.analyze(MARKETING_TASK).task_id
        self.assertEqual(first, second)
        other = self.analyzer.analyze(ENGINEERING_TASK).task_id
        self.assertNotEqual(first, other)

    def test_language_detection(self):
        self.assertEqual(self.analyzer.analyze(MARKETING_TASK).language, "pt")
        self.assertEqual(self.analyzer.analyze("Develop an ad campaign").language, "en")


class TestDiscovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = CapabilityRegistry.build(REPO_ROOT)
        cls.analyzer = HeuristicTaskAnalyzer()

    def test_marketing_discovery_ranks_copywriter_first(self):
        result = discover(self.registry, self.analyzer.analyze(MARKETING_TASK))
        ids = [c.id for c in result.candidates]
        self.assertEqual(ids[0], "agent.marketing.copywriter")
        self.assertIn("skill.marketing.direct-response-copywriting", ids)
        engineering = [i for i in ids if ".engineering." in i]
        self.assertEqual(engineering, [], "engineering must not surface for a marketing task")

    def test_engineering_discovery_ranks_engineering(self):
        result = discover(self.registry, self.analyzer.analyze(ENGINEERING_TASK))
        ids = [c.id for c in result.candidates]
        self.assertIn("agent.engineering.debugger", ids)
        marketing = [i for i in ids if ".marketing." in i]
        self.assertEqual(marketing, [])

    def test_discovery_never_returns_instructions(self):
        result = discover(self.registry, self.analyzer.analyze(MARKETING_TASK))
        blob = str(result.to_dict())
        for forbidden in ("## Instructions", "Minimum-change discipline", "five-part structure"):
            self.assertNotIn(forbidden, blob)
        self.assertTrue(result.candidates)
        for cand in result.candidates:
            self.assertIn("metadata", cand.to_dict())

    def test_discovery_measures_elapsed_and_counts(self):
        result = discover(self.registry, self.analyzer.analyze(MARKETING_TASK))
        self.assertGreater(result.elapsed_ms, 0)
        self.assertEqual(result.considered, len(self.registry))
        self.assertGreater(result.to_dict()["ignored"], 0)

    def test_discovery_is_fast_on_metadata_sized_catalogue(self):
        """Discovery must scale with metadata size, not with instructions.

        We simulate 1000 components by cloning metadata in memory and require a
        generous budget: this guards against accidental file I/O in discovery.
        """
        synthetic = CapabilityRegistry(REPO_ROOT)
        base = self.registry.get("agent.marketing.copywriter")
        for i in range(1000):
            clone = dict(base)
            clone["id"] = f"agent.marketing.synthetic{i}"
            clone["path"] = base["path"]
            synthetic.components[clone["id"]] = clone
        start = time.perf_counter()
        result = discover(synthetic, self.analyzer.analyze(MARKETING_TASK), limit=50)
        elapsed_ms = (time.perf_counter() - start) * 1000
        self.assertGreaterEqual(result.considered, 1000)
        self.assertLess(elapsed_ms, 5000, f"discovery over 1000+ metadata records took {elapsed_ms:.1f}ms")

    def test_score_components_explains_itself(self):
        comp = self.registry.get("agent.marketing.copywriter")
        spec = self.analyzer.analyze(MARKETING_TASK)
        score, reasons = score_component(comp, spec)
        self.assertGreater(score, 0)
        self.assertTrue(any(r.startswith("capability:") for r in reasons))
        self.assertTrue(any(r.startswith("category:") for r in reasons))

    def test_category_only_matches_are_damped(self):
        comp = self.registry.get("tool.marketing.market-research-tool")
        spec = self.analyzer.analyze(MARKETING_TASK)
        _, reasons = score_component(comp, spec)
        self.assertIn("category_only_damped", reasons)

    def test_limit_truncates_and_reports(self):
        result = discover(self.registry, self.analyzer.analyze(MARKETING_TASK), limit=1)
        self.assertLessEqual(len(result.candidates), 1)
        self.assertTrue(result.truncated)

    def test_type_filter_is_honoured(self):
        result = discover(
            self.registry, self.analyzer.analyze(MARKETING_TASK), types=["skill"]
        )
        self.assertTrue(all(c.type == "skill" for c in result.candidates))
        self.assertTrue(result.candidates)


class TestSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = CapabilityRegistry.build(REPO_ROOT)

    def _discover(self, task: str):
        return discover(self.registry, HeuristicTaskAnalyzer().analyze(task))

    def test_selection_drops_noise(self):
        with RealRepoSession() as session:
            found = self._discover(MARKETING_TASK)
            result = select(self.registry, found.candidates, permissions=session.permissions)
            ids = [s["id"] for s in result.selected]
            self.assertIn("agent.marketing.copywriter", ids)
            for noisy in (
                "skill.marketing.market-research",
                "tool.marketing.market-research-tool",
                "rule.marketing.refund-policy",
            ):
                self.assertNotIn(noisy, ids)
            reasons = {r["id"]: r["reason"] for r in result.rejected}
            self.assertEqual(reasons["skill.marketing.market-research"], "below_relevance_threshold")

    def test_selection_respects_permissions(self):
        from personal_setup.permissions import PermissionSet

        limited = PermissionSet.from_iterable(["component:read"])
        found = self._discover(MARKETING_TASK)
        result = select(self.registry, found.candidates, permissions=limited)
        selected_ids = {s["id"] for s in result.selected}
        # only read-only components survive; anything needing activation is rejected
        self.assertNotIn("agent.marketing.copywriter", selected_ids)
        self.assertEqual(
            rejected_ids_with_missing(result), {"agent.marketing.copywriter"}
        )
        self.assertIn("skill.marketing.direct-response-copywriting", selected_ids)

    def test_selection_preflights_dependency_permissions(self):
        """A component whose required dependency chain is not permitted is rejected."""
        from personal_setup.permissions import PermissionSet

        found = self._discover(ENGINEERING_TASK)
        limited = PermissionSet.from_iterable(
            ["component:read", "component:activate", "execution:manage", "task:intent"]
        )
        result = select(self.registry, found.candidates, permissions=limited)
        rejected = {r["id"]: r for r in result.rejected}
        workflow = rejected.get("workflow.engineering.bug-repair")
        self.assertIsNotNone(workflow)
        self.assertEqual(workflow["reason"], "dependency_permission_blocked")
        self.assertTrue(workflow["blocked"])

    def test_selection_requires_discovered_candidates(self):
        from personal_setup.permissions import PermissionSet
        from personal_setup.errors import PersonalSetupError
        from personal_setup.execution import start_execution
        from personal_setup.session import PersonalSetupSession
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            session = PersonalSetupSession(REPO_ROOT, journal_root=tmp)
            execution = start_execution(session, MARKETING_TASK)
            with self.assertRaises(PersonalSetupError):
                execution.select([])
            execution.close()

    def test_selection_reports_rejections_with_reasons(self):
        from personal_setup.permissions import PermissionSet

        found = self._discover(ENGINEERING_TASK)
        everyone = PermissionSet.from_iterable(
            ["component:read", "component:activate", "execution:manage", "task:intent",
             "filesystem:read", "filesystem:write", "code:execute", "tools:execute"]
        )
        result = select(self.registry, found.candidates, permissions=everyone)
        for rej in result.rejected:
            self.assertIn("reason", rej)
        self.assertTrue({"id", "type", "score", "reasons"} <= set(result.selected[0]))

    def test_category_only_candidates_are_not_auto_selected(self):
        """A low-signal task must not produce a fake selection."""
        with RealRepoSession() as session:
            found = self._discover("Planeje o lançamento do produto digital.")
            result = select(self.registry, found.candidates, permissions=session.permissions)
            reasons = {r["id"]: r["reason"] for r in result.rejected}
            self.assertIn("weak_match_category_only", reasons.values())
            self.assertTrue(
                all(
                    session.registry.get(s["id"])["capabilities"]
                    for s in result.selected
                )
            )

    def test_explicit_pin_bypasses_the_weak_match_filter(self):
        from personal_setup.permissions import PermissionSet

        found = self._discover("Planeje o lançamento do produto digital.")
        everyone = PermissionSet.from_iterable(
            ["component:read", "component:activate", "execution:manage", "task:intent",
             "tools:execute", "network:http", "filesystem:read"]
        )
        result = select(
            self.registry,
            found.candidates,
            permissions=everyone,
            ids=["agent.marketing.copywriter"],
        )
        self.assertEqual([s["id"] for s in result.selected], ["agent.marketing.copywriter"])

    def test_research_task_selects_research_components(self):
        with RealRepoSession() as session:
            found = self._discover(RESEARCH_TASK)
            result = select(self.registry, found.candidates, permissions=session.permissions)
            ids = {s["id"] for s in result.selected}
            self.assertIn("agent.marketing.market-researcher", ids)
            self.assertIn("tool.marketing.market-research-tool", ids)

    def test_compact_view_has_no_instructions(self):
        view = compact_view(self.registry.get("agent.engineering.developer"))
        self.assertNotIn("content", view)
        self.assertNotIn("instructions", view)
        self.assertIn("capabilities", view)


if __name__ == "__main__":
    unittest.main()
