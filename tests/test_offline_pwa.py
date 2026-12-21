import unittest
from pathlib import Path


class OfflinePwaTests(unittest.TestCase):
    """Static contract checks for the offline-first PWA (no browser needed)."""

    def setUp(self):
        self.root = Path(__file__).resolve().parent.parent
        self.sw = (self.root / "static" / "sw.js").read_text(encoding="utf-8")
        self.app_js = (self.root / "static" / "js" / "app.js").read_text(encoding="utf-8")

    def test_versioned_caches_cleaned_on_activate(self):
        self.assertIn("CACHE_PREFIX", self.sw)
        self.assertIn("CURRENT_CACHES", self.sw)
        self.assertIn("caches.delete", self.sw)
        self.assertIn('self.addEventListener("activate"', self.sw)

    def test_route_specific_strategies_and_sensitive_exclusion(self):
        for fn in ("cacheFirst", "staleWhileRevalidate", "networkFirstData",
                   "handleNavigation"):
            self.assertIn(fn, self.sw)
        self.assertIn("SENSITIVE_API", self.sw)
        self.assertIn("DATA_TTL_MS", self.sw)
        self.assertIn("DATA_MAX_ENTRIES", self.sw)
        self.assertIn("IMAGE_MAX_ENTRIES", self.sw)

    def test_upstox_private_responses_never_cached(self):
        self.assertIn("broker-quote|brokers|stream", self.sw)
        self.assertIn('url.searchParams.get("provider") === "upstox"', self.sw)
        self.assertLess(self.sw.index('if (SENSITIVE_API.test(url.pathname)'),
                        self.sw.index('if (req.mode === "navigate")'))
        self.assertIn("no-store", self.sw)

    def test_outbox_rejects_conflicts_instead_of_last_write_wins(self):
        self.assertNotIn("last-write-wins", self.app_js.lower())
        self.assertIn("_notifyConflict", self.app_js)
        self.assertIn("server state changed while offline", self.app_js)
        self.assertIn('addEventListener("online"', self.app_js)
        self.assertIn("data-offline-queue", self.app_js)
        self.assertIn("offline-conflict", self.app_js)

    def test_offline_page_manifest_and_push(self):
        self.assertTrue((self.root / "templates" / "offline.html").exists())
        manifest = (self.root / "static" / "manifest.webmanifest").read_text(encoding="utf-8")
        self.assertIn("start_url", manifest)
        self.assertIn('self.addEventListener("push"', self.sw)
        self.assertIn('self.addEventListener("notificationclick"', self.sw)


if __name__ == "__main__":
    unittest.main()
