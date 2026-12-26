import unittest
from pathlib import Path


class TestChartWorkspace(unittest.TestCase):
    def test_chart_workspace_js_exists_and_has_undo_redo_zoom(self):
        js = Path("static/js/chart_workspace.js").read_text(encoding="utf-8")
        for fn in ("createChartWorkspaceState", "addDrawing", "undo", "redo", "setZoom", "serialize"):
            self.assertIn(fn, js)


if __name__ == "__main__":
    unittest.main()
