"""Metadata and release contract checks (runs on the supported Python matrix)."""
import json
import re
import unittest
from pathlib import Path

from obg import __version__

ROOT = Path(__file__).resolve().parents[1]

class DistributionContract(unittest.TestCase):
    def test_version_and_registry_metadata(self):
        manifest = json.loads((ROOT / "server.json").read_text())
        package = manifest["packages"][0]
        self.assertEqual(manifest["version"], __version__)
        self.assertEqual(package["version"], __version__)
        self.assertEqual(package["identifier"], "openbusinessguard")
        self.assertEqual(package["transport"]["type"], "stdio")
        self.assertEqual(package["packageArguments"][0]["value"], "mcp")
        self.assertTrue(package["packageArguments"][1]["isRequired"])
        metadata = (ROOT / "pyproject.toml").read_text()
        self.assertEqual(re.search(r'^version = "([^"]+)"', metadata, re.M)[1], __version__)
        self.assertIn('readme = "README.md"', metadata)
        self.assertIn('dependencies = ["mcp>=1.20,<2"]', metadata)
        readme = (ROOT / "README.md").read_text()
        self.assertIn("mcp-name: " + manifest["name"], readme)
        self.assertIn("v" + __version__, readme)
        self.assertIn("v" + __version__, (ROOT / "obg/dashboard.html").read_text())
