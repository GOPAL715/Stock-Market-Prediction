import unittest

from sdk import StockTrackerClient


class SdkTests(unittest.TestCase):
    def test_v1_client_smoke(self):
        calls = []
        def fake_transport(method, url, headers, body):
            calls.append((method, url, headers))
            return {"status": "ok"}

        client = StockTrackerClient("http://localhost:5000", api_key="k1", transport=fake_transport)
        self.assertEqual(client.health(), {"status": "ok"})
        self.assertEqual(calls[0][1], "http://localhost:5000/api/v1/health")
        self.assertEqual(calls[0][2]["X-API-Key"], "k1")
        client.prediction("aapl")
        self.assertEqual(calls[1][1], "http://localhost:5000/api/v1/stocks/AAPL/prediction")

    def test_v1_aliases_and_sdk_against_flask_test_client(self):
        import tempfile
        from urllib.parse import urlparse

        from app import create_app
        from market import MarketEngine

        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        flask_client = app.test_client()

        # Legacy path and v1 alias return the same payload.
        legacy = flask_client.get("/api/health").get_json()
        v1 = flask_client.get("/api/v1/health").get_json()
        self.assertEqual(legacy, v1)

        def transport(method, url, headers, body):
            parsed = urlparse(url)
            path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            resp = flask_client.open(path, method=method, json=body)
            return resp.get_json()

        sdk = StockTrackerClient(transport=transport)
        self.assertEqual(sdk.health()["status"], "ok")
        self.assertEqual(sdk.stock("aapl")["symbol"], "AAPL")
        self.assertIn("trades", sdk.paper_trades())


if __name__ == "__main__":
    unittest.main()
