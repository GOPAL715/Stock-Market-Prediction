import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestAlertTemplates(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.market = MarketEngine()
        self.client = create_app(db_path=f.name, market=self.market, start_live=False,
                                 auth_required=False).test_client()

    def test_crud_and_apply_trailing(self):
        res = self.client.post("/api/alert-templates", json={
            "name": "Trail 10", "condition": "trailing", "trailing_pct": 10})
        self.assertEqual(res.status_code, 201)
        tpl = res.get_json()
        # Same name overwrites (upsert), still one template.
        self.client.post("/api/alert-templates", json={
            "name": "Trail 10", "condition": "trailing", "trailing_pct": 12})
        listed = self.client.get("/api/alert-templates").get_json()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["trailing_pct"], 12.0)
        # Apply needs no target for trailing.
        applied = self.client.post(f"/api/alert-templates/{tpl['id']}/apply",
                                   json={"symbol": "AAPL"})
        self.assertEqual(applied.status_code, 201)
        self.assertEqual(applied.get_json()["condition"], "trailing")
        self.assertEqual(applied.get_json()["trailing_pct"], 12.0)

    def test_apply_above_requires_target_and_validation(self):
        tpl = self.client.post("/api/alert-templates", json={
            "name": "Breakout", "condition": "above"}).get_json()
        self.assertEqual(self.client.post(
            f"/api/alert-templates/{tpl['id']}/apply",
            json={"symbol": "AAPL"}).status_code, 400)
        price = self.market.get("AAPL")["price"]
        ok = self.client.post(f"/api/alert-templates/{tpl['id']}/apply", json={
            "symbol": "AAPL", "target_price": price * 1.1})
        self.assertEqual(ok.status_code, 201)
        self.assertEqual(self.client.post("/api/alert-templates", json={
            "name": "", "condition": "above"}).status_code, 400)
        self.assertEqual(self.client.post("/api/alert-templates", json={
            "name": "x", "condition": "sideways"}).status_code, 400)
        self.assertEqual(self.client.delete(
            f"/api/alert-templates/{tpl['id']}").status_code, 200)
        self.assertEqual(self.client.delete("/api/alert-templates/9999").status_code, 404)


class TestAnalystTargetAlerts(unittest.TestCase):
    def test_crossing_notifies_once(self):
        def fake_fund(sc):
            return {s: {"market_cap": 1e11, "pe_ratio": 20.0, "dividend_yield": 0.5,
                        "target_mean": 9999.0} for s in sc}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        market = MarketEngine()
        app = create_app(db_path=f.name, market=market, start_live=False,
                         auth_required=False, fundamentals_fetcher=fake_fund)
        client = app.test_client()
        client.post("/api/fundamentals/refresh?market=ALL")
        client.post("/api/watchlist", json={"symbol": "AAPL"})
        fn = app.config["CHECK_TARGET_ALERTS"]
        self.assertTrue(fn(force=True))  # seeds below-target state, no notification
        self.assertEqual(client.get("/api/notifications").get_json()["notifications"], [])
        market._quotes["AAPL"]["price"] = 10001.0  # white-box price jump over target
        self.assertTrue(fn(force=True))
        notes = client.get("/api/notifications").get_json()["notifications"]
        self.assertEqual([n["kind"] for n in notes], ["analyst_target"])
        fn(force=True)  # no duplicate
        self.assertEqual(len(client.get("/api/notifications").get_json()["notifications"]), 1)


if __name__ == "__main__":
    unittest.main()
