"""Contract for the complete route-handler split out of app_runtime.py (#156)."""

import ast
import tempfile
import unittest
from pathlib import Path

from app import create_app
from market import MarketEngine

ROOT = Path(__file__).resolve().parent.parent


class RouteSplitTests(unittest.TestCase):
    def test_app_runtime_contains_no_route_handlers(self):
        source = (ROOT / "backend" / "app_runtime.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        create_app_fn = next(n for n in tree.body
                             if isinstance(n, ast.FunctionDef) and n.name == "create_app")
        decorated = []
        for node in ast.walk(create_app_fn):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    text = ast.unparse(dec)
                    if text.startswith("app.") and any(
                            text.startswith("app." + m + "(")
                            for m in ("get", "post", "put", "patch", "delete", "route")):
                        decorated.append(node.name)
        self.assertEqual(decorated, [], f"Routes still in app_runtime.py: {decorated}")
        nested_handlers = [n.name for n in create_app_fn.body
                           if isinstance(n, ast.FunctionDef) and n.name.startswith("api_")]
        self.assertEqual(nested_handlers, [])

    def test_route_handlers_live_in_web_modules(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        for endpoint in ("api_watchlist", "api_alerts", "api_screener",
                         "api_workspaces", "api_data_quality", "api_stream",
                         "billing.api_billing_checkout", "oauth.oauth_providers",
                         "feed.api_feed_status", "docs.api_docs_json",
                         "account.api_settings_get", "brokers.api_broker_quote",
                         "portfolio.api_portfolio", "backtests.api_backtest",
                         "market.api_stocks", "predictions.api_prediction"):
            self.assertTrue(app.view_functions[endpoint].__module__.startswith("backend.web."),
                            f"{endpoint} is defined outside web/")
        self.assertTrue((ROOT / "backend" / "web" / "runtime_handlers.py").is_file())


if __name__ == "__main__":
    unittest.main()

