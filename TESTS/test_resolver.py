"""Dependency resolution: required, optional, conditional, cycles, conflicts."""

from __future__ import annotations

import unittest

from support import DEFAULT_PERMISSIONS, REPO_ROOT, TempRepo

from personal_setup.errors import DependencyError
from personal_setup.permissions import PermissionSet
from personal_setup.registry import CapabilityRegistry
from personal_setup.resolver import DependencyResolver, _eval_condition, _spec_satisfies

PERMS = PermissionSet.from_iterable(DEFAULT_PERMISSIONS)


def _registry_with(*specs) -> CapabilityRegistry:
    repo = TempRepo()
    for spec in specs:
        repo.add_component(**spec)
    registry = CapabilityRegistry.build(repo.root)
    registry._test_repo = repo  # keep alive for the duration of the test
    return registry


class TestRequiredDependencies(unittest.TestCase):
    def test_required_dependency_is_pulled_in_transitively(self):
        repo = TempRepo()
        try:
            repo.add_component(cid="skill.test.leaf", ctype="skill", category="test")
            repo.add_component(
                cid="skill.test.middle",
                ctype="skill",
                category="test",
                dependencies=[{"id": "skill.test.leaf"}],
            )
            repo.add_component(
                cid="agent.test.root",
                ctype="agent",
                category="test",
                dependencies=[{"id": "skill.test.middle"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            result = DependencyResolver(registry).resolve(["agent.test.root"], permissions=PERMS)
            self.assertTrue(result.ok)
            self.assertEqual(
                set(result.ids()),
                {"agent.test.root", "skill.test.middle", "skill.test.leaf"},
            )
        finally:
            repo.cleanup()

    def test_missing_required_dependency_raises_clear_error(self):
        repo = TempRepo()
        try:
            repo.add_component(
                cid="agent.test.broken",
                ctype="agent",
                category="test",
                dependencies=[{"id": "skill.test.missing"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            with self.assertRaises(DependencyError) as ctx:
                DependencyResolver(registry).resolve(["agent.test.broken"], permissions=PERMS)
            exc = ctx.exception
            self.assertEqual(exc.details["detail_code"], "DEPENDENCY_MISSING")
            self.assertEqual(exc.details["component"], "agent.test.broken")
            self.assertEqual(exc.details["depends_on"], "skill.test.missing")
            self.assertIn("skill.test.missing", exc.message)
            self.assertIn("agent.test.broken", exc.message)
        finally:
            repo.cleanup()

    def test_cycles_are_detected_with_path(self):
        repo = TempRepo()
        try:
            repo.add_component(
                cid="skill.test.a", ctype="skill", category="test",
                dependencies=[{"id": "skill.test.b"}],
            )
            repo.add_component(
                cid="skill.test.b", ctype="skill", category="test",
                dependencies=[{"id": "skill.test.c"}],
            )
            repo.add_component(
                cid="skill.test.c", ctype="skill", category="test",
                dependencies=[{"id": "skill.test.a"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            with self.assertRaises(DependencyError) as ctx:
                DependencyResolver(registry).resolve(["skill.test.a"], permissions=PERMS)
            self.assertEqual(ctx.exception.details["detail_code"], "DEPENDENCY_CYCLE")
            cycle = ctx.exception.details["cycle"]
            self.assertEqual(cycle[0], cycle[-1])
            self.assertEqual(set(cycle), {"skill.test.a", "skill.test.b", "skill.test.c"})
        finally:
            repo.cleanup()

    def test_duplicate_requests_are_counted_not_loaded_twice(self):
        repo = TempRepo()
        try:
            repo.add_component(cid="skill.test.shared", ctype="skill", category="test")
            repo.add_component(
                cid="agent.test.one", ctype="agent", category="test",
                dependencies=[{"id": "skill.test.shared"}],
            )
            repo.add_component(
                cid="agent.test.two", ctype="agent", category="test",
                dependencies=[{"id": "skill.test.shared"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            result = DependencyResolver(registry).resolve(
                ["agent.test.one", "agent.test.two", "agent.test.one"], permissions=PERMS
            )
            self.assertEqual(result.ids().count("skill.test.shared"), 1)
            self.assertGreaterEqual(result.duplicates_prevented, 2)
        finally:
            repo.cleanup()

    def test_permission_blocked_dependency_raises(self):
        repo = TempRepo()
        try:
            repo.add_component(
                cid="skill.test.needs-writes",
                ctype="skill",
                category="test",
                grants=["filesystem:write"],
            )
            repo.add_component(
                cid="agent.test.uses-writes",
                ctype="agent",
                category="test",
                dependencies=[{"id": "skill.test.needs-writes"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            with self.assertRaises(DependencyError) as ctx:
                DependencyResolver(registry).resolve(
                    ["agent.test.uses-writes"],
                    permissions=PermissionSet.from_iterable(["component:read"]),
                )
            self.assertEqual(
                ctx.exception.details["detail_code"], "DEPENDENCY_PERMISSION_BLOCKED"
            )
        finally:
            repo.cleanup()

    def test_spec_version_conflict_is_reported(self):
        repo = TempRepo()
        try:
            repo.add_component(
                cid="skill.test.future",
                ctype="skill",
                category="test",
                extra_metadata='compatibility:\n  spec: ">=99.0"',
            )
            repo.add_component(
                cid="agent.test.wants-future",
                ctype="agent",
                category="test",
                dependencies=[{"id": "skill.test.future"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            with self.assertRaises(DependencyError) as ctx:
                DependencyResolver(registry).resolve(["agent.test.wants-future"], permissions=PERMS)
            self.assertEqual(ctx.exception.details["detail_code"], "DEPENDENCY_SPEC_CONFLICT")
        finally:
            repo.cleanup()


class TestOptionalAndConditional(unittest.TestCase):
    def setUp(self):
        self.repo = TempRepo()
        self.repo.add_component(cid="skill.test.core", ctype="skill", category="test")
        self.repo.add_component(cid="skill.test.nice", ctype="skill", category="test")
        self.repo.add_component(cid="skill.test.conditional", ctype="skill", category="test")
        self.repo.add_component(
            cid="agent.test.deps",
            ctype="agent",
            category="test",
            dependencies=[
                {"id": "skill.test.core", "kind": "required"},
                {"id": "skill.test.nice", "kind": "optional", "reason": "nice to have"},
                {
                    "id": "skill.test.conditional",
                    "kind": "conditional",
                    "when": "tasks:capability=debugging",
                },
            ],
        )
        self.registry = CapabilityRegistry.build(self.repo.root)

    def tearDown(self):
        self.repo.cleanup()

    def test_optional_is_not_loaded_by_default(self):
        result = DependencyResolver(self.registry).resolve(["agent.test.deps"], permissions=PERMS)
        self.assertNotIn("skill.test.nice", result.ids())
        self.assertEqual(
            [d["id"] for d in result.optional_available], ["skill.test.nice"]
        )

    def test_optional_loads_only_when_justified(self):
        result = DependencyResolver(self.registry).resolve(
            ["agent.test.deps"],
            permissions=PERMS,
            include_optional_justified_by={"skill.test.nice": "the brief asks for it"},
        )
        self.assertIn("skill.test.nice", result.ids())

    def test_conditional_skipped_when_condition_false(self):
        result = DependencyResolver(self.registry).resolve(
            ["agent.test.deps"], permissions=PERMS, context={"task": {"capabilities": []}}
        )
        self.assertNotIn("skill.test.conditional", result.ids())
        self.assertTrue(result.conditional_skipped)

    def test_conditional_loaded_when_condition_true(self):
        result = DependencyResolver(self.registry).resolve(
            ["agent.test.deps"],
            permissions=PERMS,
            context={"task": {"capabilities": ["debugging"]}},
        )
        self.assertIn("skill.test.conditional", result.ids())
        self.assertTrue(result.conditional_loaded)

    def test_condition_grammar(self):
        context = {
            "task": {"intents": ["fix"], "capabilities": ["debugging"], "categories": ["engineering"]},
            "active_ids": ["agent.test.deps"],
            "flags": {"has-code": True},
        }
        self.assertTrue(_eval_condition("tasks:intent=fix", context, self.registry))
        self.assertFalse(_eval_condition("tasks:intent=create", context, self.registry))
        self.assertTrue(_eval_condition("tasks:capability=debugging", context, self.registry))
        self.assertTrue(_eval_condition("flag:has-code", context, self.registry))
        self.assertFalse(_eval_condition("flag:missing", context, self.registry))
        self.assertTrue(
            _eval_condition("execution:active=agent.test.deps", context, self.registry)
        )
        self.assertFalse(_eval_condition("garbage", context, self.registry))

    def test_spec_range_evaluation(self):
        self.assertTrue(_spec_satisfies("1.0.0", ">=1.0 <2.0"))
        self.assertFalse(_spec_satisfies("2.1.0", ">=1.0 <2.0"))
        self.assertTrue(_spec_satisfies("1.4.2", "1.x"))
        self.assertFalse(_spec_satisfies("2.0.0", "1.x"))


class TestGraphEdgeCases(unittest.TestCase):
    def test_diamond_dependency_loads_leaf_once(self):
        repo = TempRepo()
        try:
            repo.add_component(cid="skill.t.leaf", ctype="skill", category="t")
            repo.add_component(
                cid="skill.t.left", ctype="skill", category="t",
                dependencies=[{"id": "skill.t.leaf"}],
            )
            repo.add_component(
                cid="skill.t.right", ctype="skill", category="t",
                dependencies=[{"id": "skill.t.leaf"}],
            )
            repo.add_component(
                cid="agent.t.top", ctype="agent", category="t",
                dependencies=[{"id": "skill.t.left"}, {"id": "skill.t.right"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            result = DependencyResolver(registry).resolve(["agent.t.top"], permissions=PERMS)
            self.assertEqual(result.ids().count("skill.t.leaf"), 1)
            self.assertGreaterEqual(result.duplicates_prevented, 1)
            # dependents come after their dependencies
            self.assertLess(result.ids().index("skill.t.leaf"), result.ids().index("skill.t.left"))
        finally:
            repo.cleanup()

    def test_optional_cycle_is_not_followed(self):
        repo = TempRepo()
        try:
            repo.add_component(
                cid="skill.t.x", ctype="skill", category="t",
                dependencies=[{"id": "skill.t.y", "kind": "optional"}],
            )
            repo.add_component(
                cid="skill.t.y", ctype="skill", category="t",
                dependencies=[{"id": "skill.t.x", "kind": "optional"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            result = DependencyResolver(registry).resolve(["skill.t.x"], permissions=PERMS)
            self.assertEqual(result.ids(), ["skill.t.x"])
            self.assertEqual([d["id"] for d in result.optional_available], ["skill.t.y"])
        finally:
            repo.cleanup()

    def test_conditional_cycle_only_triggers_when_condition_true(self):
        repo = TempRepo()
        try:
            repo.add_component(
                cid="skill.t.c", ctype="skill", category="t",
                dependencies=[{"id": "skill.t.d", "kind": "conditional", "when": "flag:go"}],
            )
            repo.add_component(
                cid="skill.t.d", ctype="skill", category="t",
                dependencies=[{"id": "skill.t.c"}],
            )
            registry = CapabilityRegistry.build(repo.root)
            ok = DependencyResolver(registry).resolve(["skill.t.d"], permissions=PERMS)
            self.assertIn("skill.t.c", ok.ids())
            with self.assertRaises(DependencyError):
                DependencyResolver(registry).resolve(
                    ["skill.t.d"], permissions=PERMS, context={"flags": {"go": True}}
                )
        finally:
            repo.cleanup()


class TestRealRepositoryResolution(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry.build(REPO_ROOT)
        self.resolver = DependencyResolver(self.registry)

    def test_marketing_chain(self):
        result = self.resolver.resolve(["agent.marketing.copywriter"], permissions=PERMS)
        self.assertTrue(result.ok)
        self.assertEqual(
            set(result.ids()),
            {
                "agent.marketing.copywriter",
                "skill.marketing.direct-response-copywriting",
                "rule.global.context-economy",
            },
        )
        self.assertEqual(
            [d["id"] for d in result.optional_available],
            ["tool.marketing.market-research-tool"],
        )

    def test_engineering_chain_shares_dependencies_once(self):
        result = self.resolver.resolve(
            ["agent.engineering.debugger", "agent.engineering.developer"], permissions=PERMS
        )
        ids = result.ids()
        self.assertEqual(ids.count("skill.engineering.ponytail-debugging"), 1)
        self.assertEqual(ids.count("rule.global.context-economy"), 1)
        # the code-analysis tool is an optional dependency of the developer and a
        # conditional one of the debugger, so it is proposed, never auto-loaded
        self.assertNotIn("tool.engineering.code-analysis-tool", ids)
        self.assertIn(
            "tool.engineering.code-analysis-tool",
            [d["id"] for d in result.optional_available],
        )

    def test_dependency_order_puts_dependencies_first(self):
        result = self.resolver.resolve(["agent.marketing.copywriter"], permissions=PERMS)
        order = result.ids()
        self.assertLess(
            order.index("skill.marketing.direct-response-copywriting"),
            order.index("agent.marketing.copywriter"),
        )


if __name__ == "__main__":
    unittest.main()
