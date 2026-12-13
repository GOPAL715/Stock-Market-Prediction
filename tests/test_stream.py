import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestStream(unittest.TestCase):
    def test_sse_connected_event_and_headers(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False).test_client()
        resp = client.get("/api/stream", buffered=False)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/event-stream", resp.headers["Content-Type"])
        first = next(resp.response)
        self.assertIn(b"connected", first)
        resp.close()


if __name__ == "__main__":
    unittest.main()
