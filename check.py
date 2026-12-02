"""Run core pricing and Sub2API self-tests with synthetic, offline data."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "plugins" / "api-balance"))
import server
import test_online_prices
import test_sub2api

catalog = {
    "models": {
        "ark:deepseek-v4.1-flash-1017": {
            "provider": "ark",
            "input": 2.0,
            "cached": 0.1,
            "output": 8.0,
            "idle": {
                "enabled": True,
                "windows": [
                    {"start": "00:30", "end": "08:30"},
                    {"start": "12:00", "end": "14:00"},
                    {"start": "18:00", "end": "24:00"},
                ],
            },
        }
    }
}

if __name__ == "__main__":
    with patch.object(server, "_codex_provider", return_value={}), patch.object(
        server.pricing_catalog, "load", return_value=catalog
    ):
        failed = server.selftest()
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(module)
                               for module in (test_sub2api, test_online_prices))
    sys.exit(failed or not unittest.TextTestRunner().run(suite).wasSuccessful())
