import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestApiDocs(unittest.TestCase):
    def test_docs_inventory(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        c = app.test_client()
        self.assertEqual(app.view_functions["docs.api_docs_json"].__module__,
                         "backend.web.docs")
        self.assertIn("store", app.extensions["stock"])
        rows = c.get("/api/docs.json").get_json()
        self.assertGreaterEqual(len(rows), 50)
        paths = {r["path"] for r in rows}
        self.assertIn("/api/stocks/<symbol>/prediction?horizon=", paths)
        self.assertIn("/api/portfolio/tax-buckets", paths)
        self.assertEqual(c.get("/api-docs").status_code, 200)

    def test_account_routes_use_account_blueprint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        for endpoint in ("account.api_settings_get", "account.api_keys_list",
                         "account.api_audit_log", "account.api_backups_list"):
            self.assertEqual(app.view_functions[endpoint].__module__,
                             "backend.web.account")

    def test_broker_routes_use_brokers_blueprint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        for endpoint in ("brokers.api_broker_credentials",
                         "brokers.api_broker_quote",
                         "brokers.api_upstox_callback",
                         "brokers.api_upstox_stream_start"):
            self.assertEqual(app.view_functions[endpoint].__module__,
                             "backend.web.brokers")

    def test_portfolio_routes_use_portfolio_blueprint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        for endpoint in ("portfolio.api_portfolio", "portfolio.api_holding_add",
                         "portfolio.api_share_create", "portfolio.api_paper_trades",
                         "portfolio.api_paper_stress"):
            self.assertEqual(app.view_functions[endpoint].__module__,
                             "backend.web.portfolio")

    def test_backtest_routes_use_backtests_blueprint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        for endpoint in ("backtests.api_backtest", "backtests.api_backtest_save",
                         "backtests.api_backtest_sweep",
                         "backtests.api_strategies_import"):
            self.assertEqual(app.view_functions[endpoint].__module__,
                             "backend.web.backtests")

    def test_market_and_prediction_routes_use_blueprints(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        for endpoint in ("market.api_stocks", "market.api_fundamentals",
                         "market.api_options", "predictions.api_prediction",
                         "predictions.api_digest"):
            self.assertEqual(app.view_functions[endpoint].__module__,
                             "backend.web.market" if endpoint.startswith("market.")
                             else "backend.web.predictions")

    def test_saved_layouts_crud(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        res = c.post("/api/layouts", json={
            "name": "Morning watch", "params": {"s1": "AAPL", "s2": "NIFTY",
                                                 "range": "1M", "type": "candles"}})
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True)[:200])
        lid = res.get_json()["id"]
        rows = c.get("/api/layouts").get_json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["params"]["s2"], "NIFTY")
        self.assertEqual(c.post("/api/layouts", json={
            "name": "", "params": {}}).status_code, 400)
        self.assertEqual(c.post("/api/layouts", json={
            "name": "x", "params": [1]}).status_code, 400)
        self.assertEqual(c.delete(f"/api/layouts/{lid}").status_code, 200)
        self.assertEqual(c.get("/api/layouts").get_json(), [])
        self.assertEqual(c.delete(f"/api/layouts/{lid}").status_code, 404)

    def test_screener_warm_status(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        res = c.post("/api/screener/warm?market=IN")
        self.assertEqual(res.status_code, 200)
        self.assertGreater(res.get_json()["total"], 0)
        st = c.get("/api/screener/warm/status").get_json()
        self.assertIn("done", st)
        self.assertEqual(st["market"], "IN")
        self.assertEqual(c.post("/api/screener/warm?market=XX").status_code, 400)
        # Scheduler hooks registered for strategy/OI alert checks.
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        self.assertIn("CHECK_STRATEGY_ALERTS", app.config)
        self.assertIn("CHECK_OI_ALERTS", app.config)

    def test_layouts_page_loads(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        res = c.get("/layouts")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Chart layouts", html)
        self.assertIn('id="replayToggle"', html)  # synced replay controls
        self.assertIn('id="replayRange"', html)
        # Magnet snap toggle lives on the stock page drawing toolbar.
        stock = c.get("/stock/AAPL")
        self.assertEqual(stock.status_code, 200)
        self.assertIn('id="magnetToggle"', stock.get_data(as_text=True))


class TestRouteAudit(unittest.TestCase):
    # Page routes intentionally not in the JSON API inventory.
    PAGE_ROUTES = {"/", "/stock/<symbol>", "/portfolio", "/predictions",
                   "/screener", "/accuracy", "/alerts", "/digest", "/learn",
                   "/data-quality", "/correlations", "/leaderboards",
                   "/dividends", "/notifications", "/account", "/settings",
                   "/api-docs", "/planner", "/compare", "/earnings-calendar",
                   "/indices/options", "/layouts",
                   "/offline", "/sw.js",
                   "/login", "/register", "/logout",
                   "/oauth/<provider>/login", "/oauth/<provider>/callback"}

    def test_every_route_documented(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        documented = set()
        for e in app.test_client().get("/api/docs.json").get_json():
            path = e["path"].split("?")[0]
            for m in e["method"].split("/"):
                documented.add((m, path))
        missing = []
        for rule in app.url_map.iter_rules():
            if rule.endpoint == "static":
                continue
            for method in (rule.methods or set()) - {"OPTIONS", "HEAD"}:
                if rule.rule in self.PAGE_ROUTES:
                    continue
                if (method, rule.rule) not in documented:
                    missing.append(f"{method} {rule.rule}")
        self.assertEqual(missing, [], f"Undocumented routes: {missing}")


class TestPwa(unittest.TestCase):
    def test_manifest_sw_and_offline(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False).test_client()
        manifest = c.get("/static/manifest.webmanifest")
        try:
            self.assertEqual(manifest.status_code, 200)
            self.assertEqual(manifest.get_json()["name"], "Stock Tracker")
        finally:
            manifest.close()
        sw = c.get("/sw.js")
        try:
            self.assertEqual(sw.status_code, 200)
            self.assertEqual(sw.headers.get("Service-Worker-Allowed"), "/")
        finally:
            sw.close()
        self.assertEqual(c.get("/offline").status_code, 200)  # public even logged out


if __name__ == "__main__":
    unittest.main()

