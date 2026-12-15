"""CLI contract: the commands documented in the Agent Contract must work."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from support import REPO_ROOT

CLI = REPO_ROOT / "bin" / "pspec"


def run_cli(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        input=stdin,
        timeout=120,
    )


class TestCli(unittest.TestCase):
    def test_info(self):
        result = run_cli("info")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertIn("entrypoints", payload)
        self.assertEqual(payload["registry"]["components"], 5)

    def test_registry_validate(self):
        result = run_cli("registry", "validate")
        self.assertEqual(result.returncode, 0, result.stdout)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])

    def test_registry_list_and_get(self):
        result = run_cli("registry", "list", "--category", "marketing")
        payload = json.loads(result.stdout)
        self.assertTrue(payload)
        self.assertTrue(all(c["category"] == "marketing" for c in payload))

        result = run_cli("registry", "get", "agent.marketing.copywriter")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["id"], "agent.marketing.copywriter")
        self.assertIn("dependencies", payload)

    def test_discover(self):
        result = run_cli("discover", "Desenvolva uma campanha de anúncios para um produto digital.")
        payload = json.loads(result.stdout)
        self.assertTrue(payload["candidates"])
        self.assertEqual(payload["candidates"][0]["id"], "agent.marketing.copywriter")
        self.assertNotIn("Identidade e responsabilidade", result.stdout)

    def test_run_full_flow(self):
        result = run_cli("run", "--task", "Analise e corrija um erro de código no pagamento.")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["activation"]["activated"])
        self.assertIn("agent.engineering.software-engineer", payload["activation"]["activated"])
        self.assertTrue(payload["closed"]["closed"])

    def test_run_close_reports_receipt_revocation(self):
        result = run_cli("run", "--task", "Escreva um anúncio de conversão para o lançamento.")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertIn("agent.marketing.copywriter", payload["activation"]["activated"])
        self.assertGreaterEqual(payload["closed"]["receipts_revoked"], 1)

    def test_errors_are_json(self):
        result = run_cli("registry", "get", "agent.does.not.exist")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "UNKNOWN_COMPONENT")

    def test_removed_commands_are_gone(self):
        for args in (["demo"], ["mcp"], ["mcp", "--stdio"]):
            result = run_cli(*args)
            self.assertNotEqual(result.returncode, 0, args)


if __name__ == "__main__":
    unittest.main()
