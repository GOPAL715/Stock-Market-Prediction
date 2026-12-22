import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

SERVER_SCRIPT = r'''
import os

from app_runtime import create_app


def fake_chain(symbol_currency, expiry=None):
    symbol = next(iter(symbol_currency))
    expiry = expiry or "2030-12-20"
    rows = []
    for strike in (145.0, 150.0, 155.0):
        rows.append({
            "strike": strike, "bid": 2.0, "ask": 2.2, "last_price": 2.1,
            "open_interest": 100, "volume": 10,
            "implied_volatility_pct": 25.0,
        })
    return {symbol: {
        "expiry": expiry, "expiries": [expiry], "current_price": 150.0,
        "calls": rows, "puts": rows,
    }}


app = create_app(
    db_path=os.environ["STOCK_DB_PATH"],
    market_mode="simulated",
    start_live=False,
    auth_required=False,
    options_chain_fetcher=fake_chain,
)
app.run(
    host="127.0.0.1", port=int(os.environ["STOCK_TEST_PORT"]),
    debug=False, use_reloader=False,
)
'''


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class PlaywrightSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError:
            raise unittest.SkipTest(
                "install requirements-test.txt for Playwright") from None

        cls._playwright_error = Error
        cls._tmp = tempfile.TemporaryDirectory()
        port = free_port()
        env = os.environ.copy()
        env.update({
            "STOCK_DB_PATH": os.path.join(cls._tmp.name, "playwright.db"),
            "STOCK_MARKET_MODE": "simulated",
            "STOCK_SECRET_KEY": "playwright-test-secret",
            "STOCK_TEST_PORT": str(port),
        })
        cls._server = subprocess.Popen(
            [sys.executable, "-c", SERVER_SCRIPT],
            cwd=os.path.dirname(os.path.dirname(__file__)),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        cls._base_url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                    f"{cls._base_url}/api/health", timeout=2) as response:
                    if response.status == 200:
                        break
            except (OSError, urllib.error.URLError):
                if cls._server.poll() is not None:
                    detail = cls._server.stderr.read()
                    raise RuntimeError(
                        f"Flask server exited early: {detail}") from None
                time.sleep(0.2)
        else:
            raise RuntimeError("Flask server did not become ready")

        cls._pw = sync_playwright().start()
        try:
            cls._browser = cls._pw.chromium.launch(headless=True)
        except cls._playwright_error as exc:
            cls._pw.stop()
            raise unittest.SkipTest(
                f"Chromium is unavailable: {exc}") from exc

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "_browser"):
            cls._browser.close()
        if hasattr(cls, "_pw"):
            cls._pw.stop()
        if hasattr(cls, "_server"):
            cls._server.terminate()
            try:
                cls._server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls._server.kill()
        if hasattr(cls, "_tmp"):
            cls._tmp.cleanup()

    def test_stock_page_chart_and_options_table_render(self):
        page = self._browser.new_page()
        try:
            page.goto(f"{self._base_url}/stock/AAPL", wait_until="domcontentloaded")
            self.assertIn("/stock/AAPL", page.url)
            self.assertIn("AAPL", page.locator("h1").first.inner_text())

            chart = page.locator("#chart")
            chart.wait_for(state="visible", timeout=30_000)
            self.assertTrue(chart.evaluate(
                "canvas => canvas.getContext('2d') !== null && canvas.width > 0"))

            # Prediction is intentionally the slowest stock-page request. Ask
            # the chain renderer directly so this smoke test remains focused
            # on the options contract instead of depending on request order.
            page.wait_for_function("() => typeof loadOptionsChain === 'function'")
            page.evaluate("() => loadOptionsChain()")
            options = page.locator("#optionsPanel table")
            options.wait_for(state="visible", timeout=30_000)
            self.assertGreater(page.locator("#optionsPanel tbody tr").count(), 0)
        finally:
            page.close()


if __name__ == "__main__":
    unittest.main()
