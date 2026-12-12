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


if __name__ == "__main__":
    unittest.main()
