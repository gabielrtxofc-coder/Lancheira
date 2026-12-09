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
        self.assertGreaterEqual(payload["registry"]["components"], 10)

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
        self.assertNotIn("## Instructions", result.stdout)

    def test_run_full_flow(self):
        result = run_cli("run", "--task", "Analise e corrija um erro de código no pagamento.")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["activation"]["activated"])
        self.assertTrue(all(".marketing." not in c["id"] for c in payload["active"]))
        self.assertTrue(payload["closed"]["closed"])

    def test_mcp_manifest(self):
        result = run_cli("mcp")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["name"], "personal-setup")
        self.assertGreaterEqual(len(payload["tools"]), 12)

    def test_mcp_stdio_server(self):
        request = json.dumps({"method": "ps_describe", "params": {}}) + "\n"
        result = run_cli("mcp", "--stdio", stdin=request)
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        self.assertTrue(lines)
        payload = json.loads(lines[0])
        self.assertTrue(payload["ok"])

    def test_errors_are_json(self):
        result = run_cli("registry", "get", "agent.does.not.exist")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "UNKNOWN_COMPONENT")


if __name__ == "__main__":
    unittest.main()
