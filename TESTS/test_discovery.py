"""Discovery and selection against a fixture catalog (independent of the real one)."""

from __future__ import annotations

import unittest

from support import (
    DEFAULT_PERMISSIONS,
    FIXTURE_BUILDER,
    FIXTURE_WRITER,
    TempRepo,
    add_standard_catalog,
)

from personal_setup.discovery import discover, quick_search, score_component
from personal_setup.permissions import PermissionSet
from personal_setup.registry import CapabilityRegistry, compact_view
from personal_setup.task import HeuristicTaskAnalyzer

PERMS = PermissionSet.from_iterable(DEFAULT_PERMISSIONS)


class DiscoveryCase(unittest.TestCase):
    """A fixture catalog plus convenience helpers."""

    def setUp(self):
        self.repo = TempRepo()
        add_standard_catalog(self.repo)
        self.registry = CapabilityRegistry.build(self.repo.root)
        self.analyzer = HeuristicTaskAnalyzer()

    def tearDown(self):
        self.repo.cleanup()

    def _discover(self, text: str, **kwargs):
        spec = self.analyzer.analyze(text, explicit=kwargs.pop("explicit", None))
        return discover(self.registry, spec, **kwargs)


class TestDiscoveryRanking(DiscoveryCase):
    def test_matching_agent_is_first(self):
        result = self._discover("Preciso escrever um texto para o lançamento.")
        self.assertTrue(result.candidates)
        self.assertEqual(result.candidates[0].id, FIXTURE_WRITER)

    def test_capability_match_is_reported_as_reason(self):
        result = self._discover("fixture task", explicit={"capabilities": ["building-capability"]})
        by_id = {c.id: c for c in result.candidates}
        self.assertIn(FIXTURE_BUILDER, by_id)
        self.assertIn("capability:building-capability", by_id[FIXTURE_BUILDER].reasons)

    def test_keyword_match_scores(self):
        comp = self.registry.get(FIXTURE_WRITER)
        spec = self.analyzer.analyze("escrever texto agora")
        score, reasons = score_component(comp, spec)
        self.assertGreater(score, 0)
        self.assertTrue(any(r.startswith("keyword:") for r in reasons))

    def test_category_only_match_is_damped(self):
        comp = self.registry.get(FIXTURE_WRITER)
        spec = self.analyzer.analyze("qualquer coisa sobre outra área")
        # force a category-only match
        spec.categories = ["test"]
        spec.keywords = []
        score, reasons = score_component(comp, spec)
        self.assertIn("category_only_damped", reasons)

    def test_disabled_component_is_excluded(self):
        self.repo.add_component(
            cid="agent.test.disabled",
            ctype="agent",
            category="test",
            status="disabled",
            capabilities=("test-capability",),
        )
        registry = CapabilityRegistry.build(self.repo.root)
        spec = self.analyzer.analyze("fixture task", explicit={"capabilities": ["test-capability"]})
        result = discover(registry, spec)
        ids = {c.id for c in result.candidates}
        self.assertNotIn("agent.test.disabled", ids)
        self.assertTrue(
            any(e["id"] == "agent.test.disabled" and e["reason"] == "status_disabled"
                for e in result.excluded)
        )

    def test_limit_truncates_and_reports(self):
        for i in range(10):
            self.repo.add_component(
                cid=f"agent.test.extra{i}",
                ctype="agent",
                category="test",
                capabilities=(f"extra-capability-{i}",),
            )
        registry = CapabilityRegistry.build(self.repo.root)
        spec = self.analyzer.analyze("fixture task", explicit={"capabilities": ["test-capability", "building-capability"]})
        result = discover(registry, spec, limit=1)
        self.assertEqual(len(result.candidates), 1)
        self.assertTrue(result.truncated)

    def test_type_and_category_filters(self):
        spec = self.analyzer.analyze("fixture task", explicit={"capabilities": ["test-capability"]})
        result = discover(self.registry, spec, types=["agent"])
        self.assertTrue(all(c.type == "agent" for c in result.candidates))
        result = discover(self.registry, spec, category="test")
        self.assertTrue(all(c.category == "test" for c in result.candidates))

    def test_quick_search_is_metadata_only(self):
        hits = quick_search(self.registry, "writer")
        self.assertIn(FIXTURE_WRITER, [h["id"] for h in hits])

    def test_compact_view_has_no_content(self):
        view = compact_view(self.registry.get(FIXTURE_WRITER))
        self.assertEqual(view["id"], FIXTURE_WRITER)
        self.assertNotIn("content", view)
        self.assertIn("permissions", view)


class TestSelection(DiscoveryCase):
    def _select(self, text, *, permissions=PERMS, **kwargs):
        spec = self.analyzer.analyze(text, explicit=kwargs.pop("explicit", None))
        result = discover(self.registry, spec, **kwargs.pop("discover_kwargs", {}))
        from personal_setup.discovery import select

        return select(self.registry, result.candidates, permissions=permissions, **kwargs)

    def test_automatic_selection_picks_founded_matches(self):
        result = self._select("Preciso escrever um texto.")
        ids = [s["id"] for s in result.selected]
        self.assertIn(FIXTURE_WRITER, ids)

    def test_weak_category_only_match_is_rejected(self):
        self.repo.add_component(
            cid="agent.test.weak",
            ctype="agent",
            category="test",
            capabilities=("unrelated-capability",),
        )
        registry = CapabilityRegistry.build(self.repo.root)
        # A task that matches the fixture category only — no keyword or
        # capability overlap with anything in the catalog.
        spec = self.analyzer.analyze(
            "blablabla zzzz", explicit={"categories": ["test"]}
        )
        discovered = discover(registry, spec)
        self.assertIn("agent.test.weak", [c.id for c in discovered.candidates])
        from personal_setup.discovery import select

        result = select(registry, discovered.candidates, permissions=PERMS)
        reasons = {r["id"]: r["reason"] for r in result.rejected}
        self.assertEqual(reasons.get("agent.test.weak"), "weak_match_category_only")

    def test_below_relevance_threshold_is_rejected_with_floor(self):
        result = self._select("Preciso escrever um texto para o lançamento.")
        rejected = {r["id"]: r for r in result.rejected}
        # the builder shares only the generic test-capability with the task
        if FIXTURE_BUILDER in rejected:
            entry = rejected[FIXTURE_BUILDER]
            self.assertIn(entry["reason"], ("below_relevance_threshold", "weak_match_category_only"))
            if entry["reason"] == "below_relevance_threshold":
                self.assertIn("floor", entry)

    def test_missing_permissions_rejects_candidate(self):
        narrow = PermissionSet.from_iterable(["component:read", "component:activate"])
        result = self._select(
            "fixture task",
            permissions=narrow,
            explicit={"capabilities": ["building-capability"]},
        )
        rejected = {r["id"]: r for r in result.rejected}
        self.assertIn(FIXTURE_BUILDER, rejected)
        self.assertEqual(rejected[FIXTURE_BUILDER]["reason"], "missing_permissions")
        self.assertIn("filesystem:write", rejected[FIXTURE_BUILDER]["missing"])

    def test_requested_filters_while_ids_pin(self):
        result = self._select("Preciso escrever um texto.")
        ids = [s["id"] for s in result.selected]
        self.assertTrue(ids)

        # ``requested`` narrows to a subset of what was discovered
        subset = self._select("Preciso escrever um texto.", requested=[FIXTURE_WRITER])
        self.assertEqual([s["id"] for s in subset.selected], [FIXTURE_WRITER])

        # ``ids`` pins exactly the named ids
        pinned = self._select("Preciso escrever um texto.", ids=[FIXTURE_WRITER])
        self.assertEqual([s["id"] for s in pinned.selected], [FIXTURE_WRITER])

    def test_unknown_requested_id_is_reported(self):
        result = self._select("Preciso escrever um texto.", requested=[FIXTURE_WRITER, "agent.test.ghost"])
        rejected = {r["id"]: r["reason"] for r in result.rejected}
        self.assertEqual(rejected.get("agent.test.ghost"), "not_in_discovery")

    def test_modes_cannot_be_combined(self):
        from personal_setup.errors import PersonalSetupError

        with self.assertRaises(PersonalSetupError) as ctx:
            self._select("Preciso escrever um texto.", ids=[FIXTURE_WRITER], requested=[FIXTURE_WRITER])
        self.assertEqual(ctx.exception.details["detail_code"], "SELECTION_MODE_AMBIGUOUS")


class TestTaskAnalyzer(unittest.TestCase):
    def test_analyzer_detects_the_five_domains(self):
        analyzer = HeuristicTaskAnalyzer()
        cases = [
            ("Escreva um copy de conversão para o lançamento.", "copywriting"),
            ("Implemente a autenticação do sistema em Python.", "code-generation"),
            ("Desenhe a interface do dashboard de vendas.", "visual-design"),
            ("Faça um pentest autorizado na API.", "security-testing"),
            ("Escreva o roteiro do episódio piloto.", "screenwriting"),
        ]
        for text, capability in cases:
            with self.subTest(text=text):
                spec = analyzer.analyze(text)
                self.assertIn(capability, spec.capabilities)


if __name__ == "__main__":
    unittest.main()
