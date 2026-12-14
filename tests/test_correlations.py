import tempfile
import unittest

from app import create_app
from market import MARKETS, UNIVERSE, MarketEngine
from tracking import _sample_symbols, correlation_matrix, market_breadth


class TestCorrelationMatrix(unittest.TestCase):
    def test_matrix_properties(self):
        m = MarketEngine()
        out = correlation_matrix(m, ["AAPL", "MSFT", "TCS"], lookback=252)
        self.assertEqual(out["symbols"], ["AAPL", "MSFT", "TCS"])
        for i in range(3):
            self.assertEqual(out["matrix"][i][i], 1.0)
            for j in range(3):
                v = out["matrix"][i][j]
                self.assertTrue(v is None or -1 <= v <= 1)
                self.assertEqual(v, out["matrix"][j][i])

    def test_endpoint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/correlations?market=IN").get_json()
        in_syms = [s for s, v in UNIVERSE.items() if MARKETS[v[2]][0] == "IN"]
        self.assertEqual(len(d["symbols"]), len(_sample_symbols(in_syms)))
        self.assertEqual(len(d["matrix"]), len(d["symbols"]))
        self.assertEqual(c.get("/api/correlations?lookback=10").status_code, 400)
        self.assertEqual(c.get("/correlations").status_code, 200)


class TestBreadth(unittest.TestCase):
    def test_breadth_direct_and_endpoint(self):
        m = MarketEngine()
        out = market_breadth(m, ["AAPL", "MSFT"])
        self.assertEqual(out["symbols"], 2)
        self.assertTrue(0 <= out["pct_above_sma50"] <= 100)
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=m, start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/market-breadth?market=IN").get_json()
        self.assertEqual(d["symbols"],
                         sum(1 for v in UNIVERSE.values() if MARKETS[v[2]][0] == "IN"))
        self.assertIn("Finance", d["by_sector"])
        self.assertEqual(c.get("/api/market-breadth?market=XX").status_code, 400)


class TestIndices(unittest.TestCase):
    def test_indices_endpoint_with_fake_fetcher(self):
        def fake():
            return [{"name": "NIFTY 50", "symbol": "^NSEI", "price": 26000.0, "change_pct": 0.5},
                    {"name": "USD/INR", "symbol": "USDINR=X", "price": 88.0, "change_pct": -0.1}]

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False, indices_fetcher=fake).test_client()
        d = c.get("/api/indices").get_json()
        self.assertEqual([i["name"] for i in d["indices"]], ["NIFTY 50", "USD/INR"])


class TestLeaderboards(unittest.TestCase):
    def test_leaderboard_direct_and_endpoint(self):
        from tracking import momentum_leaderboard

        m = MarketEngine()
        out = momentum_leaderboard(m, ["AAPL", "MSFT", "TCS"])
        top1 = out["by_horizon"]["30"]["top"]
        vals = [r["return_pct"] for r in top1]
        self.assertEqual(vals, sorted(vals, reverse=True))
        closes = m.closes("AAPL")
        expected = round((closes[-1] / closes[-31] - 1) * 100, 2)
        aapl = next(r for r in out["by_horizon"]["30"]["top"] + out["by_horizon"]["30"]["bottom"]
                    if r["symbol"] == "AAPL")
        self.assertEqual(aapl["return_pct"], expected)
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=m, start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/leaderboards?market=IN").get_json()
        self.assertEqual(len(d["by_horizon"]["7"]["top"]), 10)
        self.assertEqual(c.get("/leaderboards").status_code, 200)


class TestCorrelatedPeers(unittest.TestCase):
    def test_peer_suggestion(self):
        from tracking import most_correlated_peers

        m = MarketEngine()
        out = most_correlated_peers(m, "AAPL")
        self.assertEqual(len(out["peers"]), 5)
        self.assertTrue(all(p["symbol"] != "AAPL" for p in out["peers"]))
        vals = [p["correlation"] for p in out["peers"] if p["correlation"] is not None]
        self.assertEqual(vals, sorted(vals, reverse=True))
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=m, start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/stocks/AAPL/correlated-peers").get_json()
        self.assertEqual(d["symbol"], "AAPL")
        self.assertEqual(c.get("/api/stocks/NOPE/correlated-peers").status_code, 404)


if __name__ == "__main__":
    unittest.main()
