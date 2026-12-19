import tempfile
import unittest
from pathlib import Path

from warehouse import export_csv_stream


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


if __name__ == "__main__":
    unittest.main()
