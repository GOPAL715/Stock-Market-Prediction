import json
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
        cls._pw = sync_playwright().start()
        try:
            cls._browser = cls._pw.chromium.launch(headless=True)
        except cls._playwright_error as exc:
            cls._pw.stop()
            raise unittest.SkipTest(
                f"Chromium is unavailable: {exc}") from exc
        cls._start_server()

    @classmethod
    def _start_server(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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
                        return
            except (OSError, urllib.error.URLError):
                if cls._server.poll() is not None:
                    detail = cls._server.stderr.read()
                    raise RuntimeError(
                        f"Flask server exited early: {detail}") from None
                time.sleep(0.2)
        raise RuntimeError("Flask server did not become ready")

    @classmethod
    def _stop_server(cls):
        if hasattr(cls, "_server"):
            server = cls._server
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
            if server.stderr:
                server.stderr.close()
            del cls._server
        if hasattr(cls, "_tmp"):
            cls._tmp.cleanup()
            del cls._tmp

    def setUp(self):
        if not hasattr(self.__class__, "_server"):
            self.__class__._start_server()

    def tearDown(self):
        self.__class__._stop_server()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "_browser"):
            cls._browser.close()
        if hasattr(cls, "_pw"):
            cls._pw.stop()
        cls._stop_server()

    def test_01_stock_page_chart_and_options_table_render(self):
        page = self._browser.new_page()
        try:
            page.route(
                "**/api/**",
                lambda route: route.continue_()
                if any(path in route.request.url for path in (
                    "/api/stocks/AAPL/history",
                    "/api/stocks/AAPL/options/chain",
                )) else route.abort(),
            )
            page.goto(f"{self._base_url}/stock/AAPL", wait_until="domcontentloaded")
            self.assertIn("/stock/AAPL", page.url)
            self.assertIn("AAPL", page.locator("h1").first.inner_text())

            page.wait_for_function(
                "() => typeof loadChart === 'function' && typeof loadOptionsChain === 'function'"
            )
            page.evaluate("() => loadChart()")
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

    def _post_json(self, path, payload):
        request = urllib.request.Request(
            f"{self._base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.load(response)

    def test_02_offline_outbox_replays_and_rejects_conflicts(self):
        """Exercise the PWA queue and conflict policy in a real browser."""
        page = self._browser.new_page()
        try:
            page.route(
                "**/api/**",
                lambda route: route.continue_()
                if "/api/watchlist" in route.request.url else route.abort(),
            )
            page.goto(self._base_url, wait_until="domcontentloaded")
            page.wait_for_function("() => window.offlineQueue !== undefined")
            page.evaluate(
                """() => {
                    localStorage.removeItem("st_offline_queue_v1");
                    localStorage.removeItem("st_offline_conflicts_v1");
                    window.__offlineQueued = 0;
                    window.__offlineConflicts = [];
                    window.addEventListener("offline-queued", () => {
                        window.__offlineQueued += 1;
                    });
                    window.addEventListener("offline-conflict", (event) => {
                        window.__offlineConflicts.push(event.detail);
                    });
                }"""
            )

            page.context.set_offline(True)
            page.evaluate(
                """() => {
                    const form = document.createElement("form");
                    form.action = "/api/watchlist";
                    form.method = "post";
                    form.dataset.offlineQueue = "";
                    const symbol = document.createElement("input");
                    symbol.name = "symbol";
                    symbol.value = "AAPL";
                    form.append(symbol);
                    document.body.append(form);
                    form.requestSubmit();
                }"""
            )
            page.wait_for_function(
                """() => window.__offlineQueued >= 1 &&
                    JSON.parse(localStorage.getItem("st_offline_queue_v1") || "[]").length === 1"""
            )

            page.context.set_offline(False)
            page.evaluate("() => window.offlineQueue.flush()")
            page.wait_for_function(
                """() => JSON.parse(localStorage.getItem("st_offline_queue_v1") || "[]").length === 0"""
            )
            watchlist = page.evaluate(
                """async () => (await fetch("/api/watchlist")).json()"""
            )
            self.assertIn("AAPL", {row["symbol"] for row in watchlist})

            snapshot = page.evaluate(
                """async () => (await fetch("/api/watchlist")).json()"""
            )
            page.context.set_offline(True)
            page.evaluate(
                """snapshot => {
                    localStorage.setItem("st_offline_queue_v1", JSON.stringify([{
                        url: "/api/watchlist",
                        method: "POST",
                        body: {symbol: "NVDA"},
                        snapshotUrl: "/api/watchlist",
                        snapshot,
                    }]));
                }""",
                snapshot,
            )

            status, _ = self._post_json("/api/watchlist", {"symbol": "TSLA"})
            self.assertEqual(status, 201)

            page.context.set_offline(False)
            page.evaluate("() => window.offlineQueue.flush()")
            page.wait_for_function(
                """() => JSON.parse(localStorage.getItem("st_offline_queue_v1") || "[]").length === 0 &&
                    JSON.parse(localStorage.getItem("st_offline_conflicts_v1") || "[]").length >= 1"""
            )
            conflicts = page.evaluate(
                """() => ({
                    events: window.__offlineConflicts,
                    stored: JSON.parse(localStorage.getItem("st_offline_conflicts_v1") || "[]"),
                })"""
            )
            self.assertTrue(conflicts["events"])
            self.assertIn(
                "server state changed while offline",
                conflicts["stored"][-1]["reason"],
            )
            watchlist = page.evaluate(
                """async () => (await fetch("/api/watchlist")).json()"""
            )
            symbols = {row["symbol"] for row in watchlist}
            self.assertIn("TSLA", symbols)
            self.assertNotIn("NVDA", symbols)
        finally:
            page.close()
    def test_03_chart_touch_gestures_change_window_and_double_tap_resets(self):
        """Exercise pinch zoom, two-finger pan, and touch reset in a browser."""
        page = self._browser.new_page()
        try:
            page.route(
                "**/api/**",
                lambda route: route.continue_()
                if "/api/stocks/AAPL/history" in route.request.url else route.abort(),
            )
            page.goto(f"{self._base_url}/stock/AAPL", wait_until="domcontentloaded")
            page.wait_for_function("() => typeof loadChart === 'function'")
            page.evaluate("() => loadChart()")
            page.wait_for_function(
                "() => document.querySelector('#chart')?._chartScale?.count > 20"
            )

            initial = page.evaluate(
                """() => {
                    const view = document.querySelector('#chart')._chartScale.view;
                    return {start: view.start, end: view.end};
                }"""
            )
            self.assertEqual(initial["start"], 0)
            self.assertGreater(initial["end"], 10)

            page.evaluate(
                """() => {
                    const canvas = document.querySelector('#chart');
                    const emit = (type, pointerId, x, y) => canvas.dispatchEvent(
                        new PointerEvent(type, {
                            bubbles: true, pointerId, pointerType: 'touch',
                            isPrimary: pointerId === 1, clientX: x, clientY: y,
                        })
                    );
                    // Start two fingers, then spread them. The implementation
                    // treats the increased distance as a narrower index window.
                    emit('pointerdown', 1, 320, 160);
                    emit('pointerdown', 2, 680, 160);
                    emit('pointermove', 1, 240, 160);
                    emit('pointermove', 2, 760, 160);
                    emit('pointerup', 1, 240, 160);
                    emit('pointerup', 2, 760, 160);
                }"""
            )
            zoomed = page.evaluate(
                """() => {
                    const canvas = document.querySelector('#chart');
                    const view = canvas._chartScale.view;
                    return {start: view.start, end: view.end};
                }"""
            )
            self.assertLess(
                zoomed["end"] - zoomed["start"],
                initial["end"] - initial["start"],
                f"gesture did not zoom: initial={initial}, zoomed={zoomed}",
            )

            page.evaluate(
                """() => {
                    const canvas = document.querySelector('#chart');
                    const emit = (type, pointerId, x, y) => canvas.dispatchEvent(
                        new PointerEvent(type, {
                            bubbles: true, pointerId, pointerType: 'touch',
                            isPrimary: pointerId === 1, clientX: x, clientY: y,
                        })
                    );
                    // Move both fingers together to pan the already zoomed view.
                    emit('pointerdown', 1, 420, 160);
                    emit('pointerdown', 2, 620, 160);
                    emit('pointermove', 1, 320, 160);
                    emit('pointermove', 2, 520, 160);
                    emit('pointerup', 1, 320, 160);
                    emit('pointerup', 2, 520, 160);
                }"""
            )
            panned = page.evaluate(
                """() => {
                    const view = document.querySelector('#chart')._chartScale.view;
                    return {start: view.start, end: view.end};
                }"""
            )
            self.assertNotEqual((panned["start"], panned["end"]),
                                (zoomed["start"], zoomed["end"]))

            page.evaluate(
                """() => {
                    const canvas = document.querySelector('#chart');
                    const emit = (type, pointerId) => canvas.dispatchEvent(
                        new PointerEvent(type, {
                            bubbles: true, pointerId, pointerType: 'touch',
                            isPrimary: pointerId === 1, clientX: 500, clientY: 160,
                        })
                    );
                    emit('pointerdown', 1); emit('pointerup', 1);
                    emit('pointerdown', 1); emit('pointerup', 1);
                }"""
            )
            reset = page.evaluate(
                """() => {
                    const view = document.querySelector('#chart')._chartScale.view;
                    return {start: view.start, end: view.end};
                }"""
            )
            self.assertEqual(reset, initial)
        finally:
            page.close()

    def test_04_csp_allows_external_scripts_and_csrf_injection(self):
        """Strict CSP must not block the app's own scripts or forms."""
        page = self._browser.new_page()
        violations = []
        page.on(
            "console",
            lambda msg: violations.append(msg.text)
            if ("Content Security Policy" in msg.text
                or "Refused to" in msg.text) else None,
        )
        try:
            page.route("**/api/**", lambda route: route.abort())
            page.goto(f"{self._base_url}/login", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => typeof window.toggleBottomSheet === 'function'")
            # csrf.js attaches a hidden CSRF token to the POST login form.
            page.wait_for_function(
                """() => !!document.querySelector(
                    'form[action="/login"] input[name="csrf_token"]')"""
            )
            page.goto(f"{self._base_url}/stock/AAPL",
                      wait_until="domcontentloaded")
            page.wait_for_function(
                "() => typeof loadChart === 'function'")
            self.assertEqual(violations, [])
        finally:
            page.close()


if __name__ == "__main__":
    unittest.main()
