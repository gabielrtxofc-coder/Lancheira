"""The five demonstration scenarios from the Phase 1 specification.

Each scenario asserts behaviour, and this module also asserts the *shape* of the
claim: e.g. Scenario A must prove that engineering files were never opened.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from support import REPO_ROOT

from personal_setup.demo import (
    ENGINEERING_TASK,
    MARKETING_TASK,
    SCENARIOS,
    run_demo,
    scenario_a,
    scenario_b,
    scenario_c,
    scenario_d,
    scenario_e,
    scenario_f,
)


class TestScenarioA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = scenario_a(REPO_ROOT)

    def test_passes(self):
        self.assertTrue(self.result["passed"], self.result["checks"])

    def test_loaded_only_marketing(self):
        self.assertTrue(self.result["active"])
        self.assertTrue(
            all(".marketing." in c or c.startswith("rule.global.") for c in self.result["active"]),
            self.result["active"],
        )
        self.assertFalse([c for c in self.result["active"] if ".engineering." in c])

    def test_engineering_files_never_opened(self):
        for path in self.result["metrics"]["files_read_list"]:
            self.assertNotIn("/AGENTS/engineering/", path)
            self.assertNotIn("/SKILLS/engineering/", path)

    def test_most_of_the_library_ignored(self):
        self.assertGreaterEqual(self.result["metrics"]["components_ignored"], 8)

    def test_required_dependencies_loaded(self):
        self.assertIn("skill.marketing.direct-response-copywriting", self.result["active"])
        self.assertIn("rule.global.context-economy", self.result["active"])


class TestScenarioB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = scenario_b(REPO_ROOT)

    def test_passes(self):
        self.assertTrue(self.result["passed"], self.result["checks"])

    def test_engineering_only(self):
        self.assertTrue(all(".engineering." in c or c.startswith(("rule.global", "workflow.")) for c in self.result["active"]))
        self.assertFalse([c for c in self.result["active"] if ".marketing." in c])

    def test_shared_dependency_loaded_once(self):
        self.assertEqual(
            self.result["active"].count("skill.engineering.ponytail-debugging"), 1
        )
        self.assertGreaterEqual(self.result["metrics"]["duplicates_prevented"], 1)

    def test_one_read_per_component(self):
        self.assertEqual(
            len(self.result["metrics"]["files_read_list"]), len(self.result["active"])
        )


class TestScenarioC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = scenario_c(REPO_ROOT)

    def test_passes(self):
        self.assertTrue(self.result["passed"], self.result["checks"])

    def test_optional_not_autoloaded(self):
        self.assertNotIn(
            "tool.marketing.market-research-tool", self.result["active_without_optional"]
        )

    def test_optional_loaded_when_justified(self):
        self.assertIn(
            "tool.marketing.market-research-tool", self.result["active_with_optional"]
        )

    def test_no_duplicates(self):
        active = self.result["active_with_optional"]
        self.assertEqual(len(active), len(set(active)))


class TestScenarioD(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = scenario_d(REPO_ROOT)

    def test_passes(self):
        self.assertTrue(self.result["passed"], self.result["checks"])

    def test_every_attempt_blocked_with_reason(self):
        self.assertGreaterEqual(len(self.result["attempts"]), 6)
        for attempt in self.result["attempts"]:
            self.assertTrue(attempt["blocked"], attempt)
            self.assertTrue(attempt.get("detail_code"), attempt)

    def test_distinct_failure_modes(self):
        codes = {a["detail_code"] for a in self.result["attempts"]}
        for expected in {
            "COMPONENT_NOT_ACTIVE",
            "TOOL_NOT_AVAILABLE",
            "MISSING_GRANTS",
            "PERMISSION_NOT_HELD",
        }:
            self.assertIn(expected, codes)

    def test_security_log_written(self):
        self.assertGreater(self.result["security_events"], 0)


class TestScenarioE(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = scenario_e(REPO_ROOT)

    def test_passes(self):
        self.assertTrue(self.result["passed"], self.result["checks"])

    def test_two_specialties_coexist(self):
        active = self.result["active"]
        self.assertTrue(any(".marketing." in c for c in active))
        self.assertTrue(any(".engineering." in c for c in active))

    def test_no_permanent_composition_objects(self):
        self.assertTrue(self.result["checks"]["no_new_registry_entries"])


class TestDemoRunner(unittest.TestCase):
    def test_runner_writes_results(self):
        result = run_demo(REPO_ROOT, ["A", "E"])
        self.assertEqual(result["total"], 2)
        self.assertTrue(result["passed"])
        results_file = REPO_ROOT / "RUNTIME" / "demo-results.json"
        self.assertTrue(results_file.exists())

    def test_all_scenarios_registered(self):
        self.assertEqual(sorted(SCENARIOS), ["A", "B", "C", "D", "E", "F"])

    def test_scenario_f_is_the_library_boundary(self):
        result = scenario_f(REPO_ROOT)
        self.assertTrue(result["passed"], result["checks"])
        codes = {a.get("detail_code") for a in result["attempts"]}
        for expected in (
            "ACTIVATION_WITHOUT_DISCOVERY",
            "COMPONENT_NOT_SELECTED",
            "COMPONENT_NOT_ACTIVE",
            "SESSION_CLOSED",
        ):
            self.assertIn(expected, codes)


if __name__ == "__main__":
    unittest.main()
