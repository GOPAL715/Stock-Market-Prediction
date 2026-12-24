import unittest
from pathlib import Path


class TouchUxTests(unittest.TestCase):
    """Static contract checks for the touch/mobile UX pass (no browser)."""

    def setUp(self):
        self.root = Path(__file__).resolve().parent.parent
        self.chart = (self.root / "static" / "js" / "chart.js").read_text(encoding="utf-8")
        self.css = (self.root / "static" / "css" / "style.css").read_text(encoding="utf-8")
        self.base = (self.root / "templates" / "base.html").read_text(encoding="utf-8")
        self.shell = (self.root / "static" / "js" / "shell.js").read_text(encoding="utf-8")
        self.app_js = (self.root / "static" / "js" / "app.js").read_text(encoding="utf-8")

    def test_pinch_zoom_and_two_finger_pan_are_real(self):
        self.assertIn("pointerdown", self.chart)
        self.assertIn("pointermove", self.chart)
        self.assertIn("_viewFor", self.chart)
        self.assertIn("_installZoom", self.chart)
        self.assertIn("panIdx", self.chart)          # two-finger pan
        self.assertIn("lastDist / dist", self.chart)  # pinch scale
        self.assertIn("dblclick", self.chart)         # reset
        self.assertIn('touchAction = "pan-y"', self.chart)
        # The old inert wheel dispatch must be gone.
        self.assertNotIn('new WheelEvent("wheel"', self.chart)

    def test_tap_targets_and_bottom_sheet(self):
        self.assertIn("min-height: 44px", self.css)
        self.assertIn("min-width: 44px", self.css)
        self.assertIn(".bottom-sheet", self.css)
        self.assertIn("js/shell.js", self.base)
        self.assertIn("toggleBottomSheet", self.shell)
        self.assertIn('id="installSheet"', self.base)
        self.assertIn('class="bottom-sheet"', self.base)
        # Only one PWA prompt implementation (the dead duplicate was removed).
        self.assertNotIn("pwa-install-btn", self.app_js)


if __name__ == "__main__":
    unittest.main()
