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


if __name__ == "__main__":
    unittest.main()
