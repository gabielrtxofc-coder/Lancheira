"""Registry integrity, metadata standard and identifier uniqueness."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from support import REPO_ROOT, TempRepo, component_markdown

from personal_setup.errors import MetadataValidationError
from personal_setup.metadata import (
    extract_metadata_block,
    load_component_file,
    parse_simple_yaml,
    strip_metadata_block,
    validate_metadata,
)
from personal_setup.registry import CapabilityRegistry


class TestMetadataStandard(unittest.TestCase):
    def test_repository_components_validate(self):
        files = sorted(
            p for p in REPO_ROOT.rglob("*.md")
            if p.relative_to(REPO_ROOT).parts[0]
            in {"AGENTS", "SKILLS", "TOOLS", "WORKFLOWS", "RULES"}
        )
        self.assertEqual(len(files), 5)
        for path in files:
            with self.subTest(path=path.name):
                meta = load_component_file(path)
                self.assertTrue(meta.id.startswith(meta.type + "."))
                self.assertTrue(meta.data["description"])
                self.assertGreaterEqual(len(meta.data["capabilities"]), 1)

    def test_missing_metadata_block_is_rejected(self):
        with TempRepo() as repo:
            path = repo.add("SKILLS/test/bare.md", "# No metadata here\n")
            with self.assertRaises(MetadataValidationError):
                load_component_file(path)

    def test_unknown_keys_are_rejected(self):
        with TempRepo() as repo:
            path = repo.add_component(
                cid="skill.test.unknown-key",
                ctype="skill",
                category="test",
                extra_metadata="typo_field: true",
            )
            with self.assertRaises(MetadataValidationError) as ctx:
                load_component_file(path)
            self.assertIn("unknown property", " ".join(ctx.exception.details["errors"]))

    def test_id_prefix_must_match_type(self):
        with TempRepo() as repo:
            path = repo.add_component(cid="agent.test.wrong-type", ctype="skill", category="test")
            with self.assertRaises(MetadataValidationError) as ctx:
                load_component_file(path)
            self.assertIn("id prefix must match type", " ".join(ctx.exception.details["errors"]))

    def test_conditional_dependency_requires_when(self):
        with TempRepo() as repo:
            path = repo.add_component(
                cid="skill.test.cond",
                ctype="skill",
                category="test",
                dependencies=[{"id": "skill.test.dep", "kind": "conditional"}],
            )
            repo.add_component(cid="skill.test.dep", ctype="skill", category="test")
            with self.assertRaises(MetadataValidationError) as ctx:
                load_component_file(path)
            self.assertIn("requires 'when'", " ".join(ctx.exception.details["errors"]))

    def test_self_dependency_rejected(self):
        with TempRepo() as repo:
            path = repo.add_component(
                cid="skill.test.self",
                ctype="skill",
                category="test",
                dependencies=[{"id": "skill.test.self"}],
            )
            with self.assertRaises(MetadataValidationError) as ctx:
                load_component_file(path)
            self.assertIn("cannot depend on itself", " ".join(ctx.exception.details["errors"]))

    def test_permission_requires_and_grants_cannot_overlap(self):
        with TempRepo() as repo:
            path = repo.add_component(
                cid="skill.test.perm",
                ctype="skill",
                category="test",
                grants=["filesystem:read"],
                requires=["filesystem:read"],
            )
            with self.assertRaises(MetadataValidationError) as ctx:
                load_component_file(path)
            self.assertIn("also required", " ".join(ctx.exception.details["errors"]))

    def test_yaml_subset_parser_handles_nested_structures(self):
        text = """
        id: skill.test.nested
        capabilities: [a, b, c]
        dependencies:
          - id: skill.test.one
            kind: required
            reason: "needs one"
          - id: skill.test.two
            kind: optional
        permissions:
          grants: [component:read]
          requires: []
        entrypoints:
          tools:
            - name: sniff
              description: probe
              input_schema:
                type: object
                required: [value]
                properties:
                  value:
                    type: string
        """
        data = parse_simple_yaml(text)
        self.assertEqual(data["capabilities"], ["a", "b", "c"])
        self.assertEqual(data["dependencies"][0]["reason"], "needs one")
        self.assertEqual(data["dependencies"][1]["kind"], "optional")
        self.assertEqual(data["entrypoints"]["tools"][0]["name"], "sniff")
        self.assertEqual(data["entrypoints"]["tools"][0]["input_schema"]["properties"]["value"]["type"], "string")

    def test_defaults_are_applied(self):
        data, _ = validate_metadata(
            {
                "spec_version": "1.0.0",
                "id": "rule.test.defaults",
                "name": "Defaults",
                "type": "rule",
                "category": "test",
                "description": "A rule that omits optional fields entirely.",
                "capabilities": ["defaulting"],
                "permissions": {"grants": ["component:read"]},
            }
        )
        self.assertEqual(data["status"], "stable")
        self.assertEqual(data["dependencies"], [])
        self.assertEqual(data["activation"]["mode"], "agent")
        self.assertEqual(data["permissions"]["requires"], [])

    def test_strip_removes_only_metadata_block(self):
        text = (REPO_ROOT / "AGENTS/marketing/copywriter.md").read_text(encoding="utf-8")
        body = strip_metadata_block(text)
        self.assertNotIn("personal-setup:metadata", body)
        self.assertIn("## Identidade e responsabilidade", body)


class TestRegistryIntegrity(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry.build(REPO_ROOT)

    def test_repository_index_is_clean(self):
        self.assertTrue(self.registry.integrity["ok"], self.registry.integrity["errors"])
        self.assertEqual(len(self.registry), 5)
        by_type = self.registry.stats["by_type"]
        # The official catalog is the five real agents; the other types stay
        # empty on purpose (see ADR-014) and are only exercised via fixtures.
        self.assertEqual(by_type.get("agent", 0), 5)
        for component_type in ("skill", "tool", "workflow", "rule"):
            self.assertEqual(by_type.get(component_type, 0), 0, component_type)

    def test_committed_index_matches_filesystem(self):
        health = self.registry.validate()
        self.assertTrue(health["ok"], health)
        self.assertEqual(health["drift"], [])

    def test_ids_are_unique(self):
        ids = self.registry.ids()
        self.assertEqual(len(ids), len(set(ids)))

    def test_query_by_id(self):
        comp = self.registry.get("agent.marketing.copywriter")
        self.assertEqual(comp["type"], "agent")
        with self.assertRaises(Exception):
            self.registry.get("agent.does.not.exist")

    def test_duplicate_ids_are_detected(self):
        with TempRepo() as repo:
            repo.add_component(cid="skill.test.dup", ctype="skill", category="test")
            repo.add_component(cid="skill.test.dup", ctype="skill", category="other")
            reg = CapabilityRegistry.build(repo.root)
            codes = [e["code"] for e in reg.integrity["errors"]]
            self.assertIn("DUPLICATE_ID", codes)
            self.assertFalse(reg.integrity["ok"])

    def test_missing_dependency_is_reported(self):
        with TempRepo() as repo:
            repo.add_component(
                cid="skill.test.orphan",
                ctype="skill",
                category="test",
                dependencies=[{"id": "skill.test.ghost"}],
            )
            reg = CapabilityRegistry.build(repo.root)
            codes = [e["code"] for e in reg.integrity["errors"]]
            self.assertIn("MISSING_DEPENDENCY", codes)

    def test_dangling_relationship_is_a_warning(self):
        with TempRepo() as repo:
            repo.add_component(
                cid="skill.test.dangling",
                ctype="skill",
                category="test",
                extra_metadata="tools: [tool.test.absent]",
            )
            reg = CapabilityRegistry.build(repo.root)
            codes = [w["code"] for w in reg.integrity["warnings"]]
            self.assertIn("DANGLING_RELATION", codes)

    def test_scan_counts_files_and_rebuild_is_deterministic(self):
        first = self.registry.stats["total"]
        rebuilt = CapabilityRegistry.build(REPO_ROOT)
        self.assertEqual(first, rebuilt.stats["total"])
        self.assertEqual(
            self.registry.integrity["fingerprint"], rebuilt.integrity["fingerprint"]
        )

    def test_loader_rejects_file_that_drifted_after_indexing(self):
        import shutil

        from personal_setup.errors import RegistryError
        from personal_setup.loader import ComponentLoader

        with TempRepo() as repo:
            path = repo.add_component(cid="skill.test.drift", ctype="skill", category="test")
            reg = CapabilityRegistry.build(repo.root)
            path.write_text(path.read_text() + "\n<!-- edited -->\n", encoding="utf-8")
            loader = ComponentLoader(reg, repo.root)
            with self.assertRaises(RegistryError) as ctx:
                loader.load("skill.test.drift")
            self.assertEqual(ctx.exception.code, "REGISTRY_ERROR")

    def test_missing_component_file_is_reported_on_load(self):
        from personal_setup.errors import RegistryError
        from personal_setup.loader import ComponentLoader

        with TempRepo() as repo:
            path = repo.add_component(cid="skill.test.vanish", ctype="skill", category="test")
            reg = CapabilityRegistry.build(repo.root)
            path.unlink()
            loader = ComponentLoader(reg, repo.root)
            with self.assertRaises(RegistryError) as ctx:
                loader.load("skill.test.vanish")
            self.assertIn("does not exist", ctx.exception.message)

    def test_search_by_category_capability_type_and_tag(self):
        marketing = self.registry.by_category("marketing")
        self.assertTrue(all(c["category"] == "marketing" for c in marketing))
        self.assertEqual({c["id"] for c in marketing}, {"agent.marketing.copywriter"})

        copylike = self.registry.by_capability("copywriting")
        self.assertEqual({c["id"] for c in copylike}, {"agent.marketing.copywriter"})

        agents = self.registry.by_type("agent")
        self.assertEqual(len(agents), 5)

        from personal_setup.registry import FilterSpec

        tagged = self.registry.search(FilterSpec(tags=["security"]))
        self.assertEqual({c["id"] for c in tagged}, {"agent.security.hacker"})

    def test_index_contains_metadata_only(self):
        index = json.loads((REPO_ROOT / "REGISTRY" / "index.json").read_text(encoding="utf-8"))
        for comp in index["components"]:
            self.assertNotIn("content", comp)
            self.assertNotIn("instructions", comp)
            self.assertIn("path", comp)
            self.assertIn("file_sha256", comp)
        raw = json.dumps(index)
        # instruction bodies must not leak into the catalogue
        self.assertNotIn("## Identidade e responsabilidade", raw)
        self.assertNotIn("## Instruções operacionais", raw)


if __name__ == "__main__":
    unittest.main()
