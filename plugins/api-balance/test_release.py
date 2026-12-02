import json
import os
import subprocess
import sys
import tempfile
import unittest

import server

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))

RESOLVE_DATA_DIR = """
import os
import sys
import pricing_catalog
expected = os.path.normcase(os.path.abspath(sys.argv[1]))
actual = os.path.normcase(os.path.abspath(pricing_catalog.DATA_DIR))
sys.exit(0 if actual == expected else 3)
"""


class ReleaseTests(unittest.TestCase):
    def resolve_data_dir(self, explicit=None, with_user_config=False):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as data:
            user_dir = os.path.join(home, ".codex", "token-lens")
            if with_user_config:
                os.makedirs(user_dir, exist_ok=True)
                with open(os.path.join(user_dir, "config.json"), "w", encoding="utf-8") as handle:
                    handle.write("{}")

            env = os.environ.copy()
            env["PYTHONPATH"] = PLUGIN_DIR
            env["HOME"] = home
            env["USERPROFILE"] = home
            env["API_BALANCE_NO_WIDGET"] = "1"
            env.pop("API_BALANCE_DATA_DIR", None)
            if explicit:
                env["API_BALANCE_DATA_DIR"] = explicit or data
            expected = explicit or (user_dir if with_user_config else PLUGIN_DIR)

            result = subprocess.run(
                [sys.executable, "-B", "-c", RESOLVE_DATA_DIR, expected],
                cwd=data,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, "data directory resolution failed")

    def test_explicit_data_dir_takes_priority(self):
        with tempfile.TemporaryDirectory() as explicit:
            self.resolve_data_dir(explicit=explicit, with_user_config=True)

    def test_existing_user_config_selects_its_directory(self):
        self.resolve_data_dir(with_user_config=True)

    def test_first_run_falls_back_to_plugin_directory(self):
        self.resolve_data_dir()

    def test_mcp_version_comes_from_plugin_manifest(self):
        with open(os.path.join(PLUGIN_DIR, ".codex-plugin", "plugin.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
        self.assertEqual(manifest["version"], "2.2.2")
        self.assertEqual(server.SERVER_VERSION, manifest["version"])

    def test_launcher_can_recover_a_hidden_widget(self):
        with open(os.path.join(PLUGIN_DIR, "widget.cmd"), encoding="utf-8") as handle:
            launcher = handle.read()
        self.assertIn("API_BALANCE_DATA_DIR", launcher)
        self.assertIn("--recover-hidden", launcher)


if __name__ == "__main__":
    unittest.main()
