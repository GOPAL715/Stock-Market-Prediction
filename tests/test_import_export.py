import tempfile
import unittest

from app import create_app
from market import MarketEngine


def make_client():
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    return create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                      auth_required=False).test_client()


class TestImportExport(unittest.TestCase):
    def test_import_is_scoped_to_selected_workspace(self):
        from unittest.mock import patch

        client = make_client()
        store = client.application.config["STORE"]
        personal = store.default_workspace_for(0)["id"]
        team = store.create_workspace(0, "Team")["id"]
        payload = {
            "watchlist": ["AAPL"],
            "holdings": [{"symbol": "MSFT", "qty": 2, "avg_buy_price": 100}],
            "alerts": [{"symbol": "NVDA", "condition": "above",
                        "target_price": 200, "active": False}],
            "presets": [{"name": "team", "params": {"sector": "Technology"}}],
        }
        with tempfile.TemporaryDirectory() as backup_dir:
            with patch.dict("os.environ", {"STOCK_BACKUP_DIR": backup_dir}):
                response = client.post("/api/import", json=payload,
                                       headers={"X-Workspace-Id": str(team)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(store.watchlist(0, workspace_id=team), ["AAPL"])
        self.assertEqual(store.watchlist(0, workspace_id=personal), [])
        self.assertEqual([h["symbol"] for h in store.holdings(0, workspace_id=team)], ["MSFT"])
        self.assertEqual(store.holdings(0, workspace_id=personal), [])
        alerts = store.alerts(user_id=0, workspace_id=team)
        self.assertEqual(len(alerts), 1)
        self.assertFalse(alerts[0]["active"])
        self.assertEqual(store.alerts(user_id=0, workspace_id=personal), [])
        self.assertEqual([p["name"] for p in store.presets(0, workspace_id=team)], ["team"])
        self.assertEqual(store.presets(0, workspace_id=personal), [])

    def test_roundtrip(self):
        src = make_client()
        src.post("/api/watchlist", json={"symbol": "AAPL"})
        src.post("/api/portfolio", json={"symbol": "AAPL", "qty": 3, "buy_price": 100})
        src.post("/api/alerts", json={"symbol": "NVDA", "condition": "above",
                                      "target_price": 200, "note": "hi"})
        src.post("/api/screener/presets", json={"name": "p1", "params": {"sector": "Technology"}})
        res = src.get("/api/export")
        self.assertIn("attachment", res.headers["Content-Disposition"])
        payload = res.get_json()
        self.assertEqual(payload["watchlist"], ["AAPL"])
        self.assertEqual(payload["holdings"][0]["qty"], 3)

        dst = make_client()
        out = dst.post("/api/import", json=payload).get_json()
        self.assertEqual(out["watchlist_added"], 1)
        self.assertEqual(out["holdings_imported"], 1)
        self.assertEqual(out["alerts_imported"], 1)
        self.assertEqual(out["presets_imported"], 1)
        self.assertEqual(dst.get("/api/watchlist").get_json()[0]["symbol"], "AAPL")
        self.assertEqual(dst.get("/api/screener/presets").get_json()[0]["name"], "p1")

    def test_import_skips_invalid_and_validates(self):
        client = make_client()
        self.assertEqual(client.post("/api/import", json=[1, 2]).status_code, 400)
        out = client.post("/api/import", json={
            "watchlist": ["NOPE", "MSFT"],
            "holdings": [{"symbol": "NOPE", "qty": 1, "avg_buy_price": 1},
                         {"symbol": "MSFT", "qty": -1, "avg_buy_price": 1}],
            "alerts": [{"symbol": "MSFT", "condition": "sideways", "target_price": 1}],
        }).get_json()
        self.assertEqual(out["watchlist_added"], 1)
        self.assertEqual(out["holdings_imported"], 0)
        self.assertEqual(out["alerts_imported"], 0)
        self.assertGreaterEqual(out["skipped"], 4)


    def test_import_takes_pre_backup(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from db import Store

        dst = make_client()
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"STOCK_BACKUP_DIR": td}):
                out = dst.post("/api/import", json={"watchlist": ["AAPL"]}).get_json()
            self.assertIsNotNone(out["backup"])
            backup_file = Path(td) / out["backup"]
            self.assertTrue(backup_file.exists())
            # The safety backup captures pre-import state (empty watchlist).
            self.assertEqual(Store(backup_file).watchlist(0), [])
        self.assertEqual(dst.get("/api/watchlist").get_json()[0]["symbol"], "AAPL")


    def test_broker_xlsx_import(self):
        import io as _io

        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Symbol", "Qty", "Avg. Price"])
        ws.append(["RELIANCE.NS", 5, 2500.0])
        ws.append(["AAPL", 3, 200.0])
        buf = _io.BytesIO()
        wb.save(buf)
        client = make_client()
        res = client.post("/api/portfolio/import-csv", data={
            "file": (_io.BytesIO(buf.getvalue()), "holdings.xlsx")},
            content_type="multipart/form-data")
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True)[:200])
        data = res.get_json()
        self.assertEqual(data["imported"], 2)
        pf = client.get("/api/portfolio").get_json()
        syms = {h["symbol"] for h in pf["holdings"]}
        self.assertTrue({"RELIANCE", "AAPL"} <= syms)

    def test_broker_csv_import(self):
        import os
        import tempfile
        from unittest.mock import patch

        client = make_client()
        csv_text = ("Tradingsymbol,Qty.,Avg. Price\n"
                    "RELIANCE-EQ,10,2500\nAAPL,3,180\nNOPE,1,10\nMSFT,bad,100\n")
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"STOCK_BACKUP_DIR": td}):
                out = client.post("/api/portfolio/import-csv",
                                  json={"csv": csv_text}).get_json()
        self.assertEqual(out["imported"], 2)
        self.assertEqual(out["unknown"], ["NOPE"])
        self.assertGreaterEqual(out["skipped"], 2)
        self.assertIsNotNone(out["backup"])
        holdings = client.get("/api/portfolio").get_json()["holdings"]
        self.assertEqual({h["symbol"] for h in holdings}, {"AAPL", "RELIANCE"})
        self.assertEqual(client.post("/api/portfolio/import-csv",
                                     json={"csv": "a,b\n1,2"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
