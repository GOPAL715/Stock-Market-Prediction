import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from warehouse import (cleanup_exports, export_csv_stream, export_query,
                       write_manifest)


class WarehouseExportTests(unittest.TestCase):
    def test_counts_and_checksums(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "prices.csv"
            res = export_csv_stream(
                [{"symbol": "AAPL", "close": 195.0}, {"symbol": "MSFT", "close": 420.0}],
                out,
                ["symbol", "close"],
            )
            self.assertEqual(res["rows"], 2)
            self.assertEqual(len(res["sha256"]), 64)
            self.assertEqual(res["sha256"],
                             hashlib.sha256(out.read_bytes()).hexdigest())

    def test_streams_large_generator_without_buffering_and_writes_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "preds.csv"

            def rows():
                for i in range(5000):
                    yield {"id": i, "symbol": "AAPL", "predicted_price": float(i)}

            info = export_csv_stream(rows(), out, ["id", "symbol", "predicted_price"])
            self.assertEqual(info["rows"], 5000)
            manifest = write_manifest(td, "preds", info)
            on_disk = json.loads((Path(td) / "preds.manifest.json").read_text())
            self.assertEqual(on_disk, manifest)
            self.assertEqual(on_disk["rows"], 5000)
            self.assertEqual(on_disk["sha256"], info["sha256"])
            self.assertEqual(on_disk["schema_version"], 1)
            self.assertEqual(on_disk["columns"], ["id", "symbol", "predicted_price"])

    def test_export_query_streams_sqlite_rows(self):
        from db import Store
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        store = Store(tmp.name)
        with store._connect() as conn:
            conn.execute("INSERT INTO paper_trades (user_id, symbol, side, qty, price) "
                         "VALUES (0, 'AAPL', 'buy', 2, 100)")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "trades.csv"
            with store._connect() as conn:
                info = export_query(
                    conn,
                    "SELECT id, symbol, side, qty, price FROM paper_trades",
                    (), out, ["id", "symbol", "side", "qty", "price"])
            self.assertEqual(info["rows"], 1)
            self.assertIn("AAPL,buy,2", out.read_text())

    def test_cleanup_keeps_newest_exports_and_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            for i in range(4):
                p = Path(td) / f"prices-2026010{i}.csv"
                p.write_text("a")
                os.utime(p, (1000 + i, 1000 + i))
            manifest = Path(td) / "prices.manifest.json"
            manifest.write_text("{}")
            removed = cleanup_exports(td, keep=2)
            self.assertEqual(len(removed), 2)
            remaining = sorted(p.name for p in Path(td).iterdir())
            self.assertEqual(
                [n for n in remaining if n.endswith(".csv")],
                ["prices-20260102.csv", "prices-20260103.csv"])
            self.assertIn("prices.manifest.json", remaining)


class WarehouseJobTests(unittest.TestCase):
    def test_job_exports_and_is_idempotent(self):
        from app import create_app
        from market import MarketEngine
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        store = app.config["STORE"]
        with store._connect() as conn:
            conn.execute("INSERT INTO paper_trades (user_id, symbol, side, qty, price) "
                         "VALUES (0, 'AAPL', 'buy', 2, 100)")
        with tempfile.TemporaryDirectory() as td:
            jq = app.config["JOB_QUEUE"]
            job = jq.enqueue(0, "warehouse_export",
                             {"out_dir": td, "kinds": ["trades"], "keep": 2})
            self.assertEqual(job["status"], "done", job.get("error"))
            csvs = list(Path(td).glob("trades-*.csv"))
            self.assertEqual(len(csvs), 1)
            manifest = json.loads((Path(td) / "trades.manifest.json").read_text())
            self.assertEqual(manifest["rows"], 1)
            self.assertEqual(manifest["sha256"],
                             hashlib.sha256(csvs[0].read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
