import unittest
from pathlib import Path


class TestNiftyDashboard(unittest.TestCase):
    def test_template_has_all_six_sections(self):
        html = Path("templates/nifty.html").read_text(encoding="utf-8")
        for sec in (
            "sec-dashboard",
            "sec-predictions",
            "sec-monitoring",
            "sec-intelligence",
            "sec-accuracy",
            "sec-strategy",
        ):
            self.assertIn(sec, html)

    def test_js_exists(self):
        js = Path("static/js/nifty_dashboard.js").read_text(encoding="utf-8")
        self.assertIn("initNiftyDashboard", js)


if __name__ == "__main__":
    unittest.main()
