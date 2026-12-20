import json
import unittest
from pathlib import Path


class OfflinePwaTests(unittest.TestCase):
    def test_pwa_shell_and_offline_queue(self):
        root = Path(__file__).resolve().parent.parent
        self.assertTrue((root / "static" / "sw.js").exists())
        manifest = json.loads((root / "static" / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertIn("name", manifest)
        app_js = (root / "static" / "js" / "app.js").read_text(encoding="utf-8")
        self.assertIn("offlineQueue", app_js)


if __name__ == "__main__":
    unittest.main()
