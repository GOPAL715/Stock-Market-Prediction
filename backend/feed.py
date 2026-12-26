"""Real-time market data feeds with reconnect/backoff and stale detection.

Provider-agnostic: a feed supplies a reader factory that yields quote dicts
(``{"symbol": ..., "price": ...}``). Failures trigger exponential backoff
reconnect; missing messages past ``stale_after_s`` mark the feed stale.
Live WebSocket reader uses the ``websockets`` dependency; all tests inject a
fake reader so they stay offline.
"""

import json
import random
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

DEFAULT_STALE_AFTER_S = 30.0
DEFAULT_BASE_BACKOFF_S = 1.0
DEFAULT_MAX_BACKOFF_S = 30.0


def backoff_delay(attempt: int, base_s: float = DEFAULT_BASE_BACKOFF_S,
                  max_s: float = DEFAULT_MAX_BACKOFF_S,
                  jitter: float = 0.0) -> float:
    """Exponential backoff with optional deterministic jitter."""
    delay = min(float(max_s), float(base_s) * (2 ** max(0, int(attempt) - 1)))
    if jitter:
        delay += random.uniform(0.0, min(float(jitter), delay))
    return delay


def feed_stale(last_message_at: Any,
               stale_after_s: float = DEFAULT_STALE_AFTER_S,
               now: float | None = None) -> bool:
    """True when no message arrived within ``stale_after_s``."""
    if not last_message_at:
        return True
    try:
        if isinstance(last_message_at, (int, float)):
            ts = float(last_message_at)
        else:
            ts = datetime.fromisoformat(str(last_message_at)).timestamp()
    except (TypeError, ValueError):
        return True
    current = time.time() if now is None else float(now)
    return (current - ts) > float(stale_after_s)


def websocket_reader(url: str, headers: dict[str, str] | None = None,
                     timeout_s: float = 10.0) -> Any:
    """Yield quote dicts from a live WebSocket JSON feed."""
    from websockets.sync.client import connect

    with connect(url, additional_headers=headers or {}, open_timeout=timeout_s) as ws:
        for raw in ws:
            msg = json.loads(raw)
            if isinstance(msg, dict):
                yield msg


class RealtimeFeed:
    """One reconnecting feed with observable status."""

    def __init__(self, name: str, symbols: list[str] | tuple[str, ...],
                 reader_factory: Callable[[list[str]], Any], *,
                 on_quote: Callable[[dict[str, Any]], None] | None = None,
                 on_status: Callable[[dict[str, Any]], None] | None = None,
                 stale_after_s: float = DEFAULT_STALE_AFTER_S,
                 base_backoff_s: float = DEFAULT_BASE_BACKOFF_S,
                 max_backoff_s: float = DEFAULT_MAX_BACKOFF_S,
                 jitter: float = 0.25, max_attempts: int | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.name = str(name)
        self.symbols = list(symbols or [])
        self._reader_factory = reader_factory
        self._on_quote = on_quote
        self._on_status = on_status
        self.stale_after_s = float(stale_after_s)
        self.base_backoff_s = float(base_backoff_s)
        self.max_backoff_s = float(max_backoff_s)
        self.jitter = float(jitter)
        self.max_attempts = max_attempts
        self._clock = clock
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._reader_close: Callable[[], Any] | None = None
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "provider": self.name, "symbols": self.symbols,
            "running": False, "connected": False, "reconnecting": False,
            "stale": True, "attempts": 0, "backoff_s": 0.0,
            "last_message_at": None, "last_error": None,
            "messages_received": 0, "quotes": {},
        }

    def _notify_status(self) -> None:
        if self._on_status:
            try:
                self._on_status(self.status())
            except Exception:
                pass

    def status(self) -> dict[str, Any]:
        with self._lock:
            snap = dict(self._state)
            snap["quotes"] = dict(self._state["quotes"])
        snap["stale"] = feed_stale(snap["last_message_at"], self.stale_after_s,
                                   now=self._clock())
        return snap

    def start(self) -> "RealtimeFeed":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        with self._lock:
            self._state["running"] = True
            self._state["attempts"] = 0
            self._state["backoff_s"] = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"feed-{self.name}")
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        closer = self._reader_close
        if closer:
            try:
                closer()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        with self._lock:
            self._state["running"] = False
            self._state["connected"] = False
            self._state["reconnecting"] = False
        self._notify_status()

    def reconnect(self) -> None:
        """Drop the current connection and retry immediately with reset backoff."""
        with self._lock:
            self._state["attempts"] = 0
            self._state["backoff_s"] = 0.0
            self._state["reconnecting"] = True
        closer = self._reader_close
        if closer:
            try:
                closer()
            except Exception:
                pass
        self._wake.set()
        self._notify_status()

    def _close_reader(self) -> None:
        closer = self._reader_close
        self._reader_close = None
        if closer:
            try:
                closer()
            except Exception:
                pass

    def _wait(self, seconds: float) -> None:
        # Interruptible wait so stop()/reconnect() take effect immediately.
        end = time.monotonic() + seconds
        while not self._stop.is_set() and not self._wake.is_set():
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            self._wake.wait(timeout=min(remaining, 0.2))
        self._wake.clear()

    def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            self._wake.clear()
            attempt += 1
            with self._lock:
                self._state["attempts"] = attempt
                self._state["reconnecting"] = attempt > 1
                self._state["backoff_s"] = 0.0
            reader = None
            try:
                result = self._reader_factory(self.symbols)
                if hasattr(result, "__enter__"):
                    reader = result.__enter__()
                    self._reader_close = lambda _r=result: _r.__exit__(None, None, None)
                elif hasattr(result, "close"):
                    reader = result
                    self._reader_close = result.close
                else:
                    reader = result
                with self._lock:
                    self._state["connected"] = True
                    self._state["reconnecting"] = False
                    self._state["last_error"] = None
                self._notify_status()
                for msg in reader:
                    if self._stop.is_set() or self._wake.is_set():
                        break
                    if not isinstance(msg, dict):
                        continue
                    symbol = str(msg.get("symbol") or "").upper()
                    with self._lock:
                        self._state["last_message_at"] = datetime.fromtimestamp(
                            self._clock(), UTC).isoformat()
                        self._state["messages_received"] += 1
                        if symbol:
                            self._state["quotes"][symbol] = msg
                    if self._on_quote:
                        try:
                            self._on_quote(msg)
                        except Exception:
                            pass
                if self._wake.is_set():
                    attempt = 0  # explicit reconnect resets backoff
                    continue
            except Exception as exc:
                with self._lock:
                    self._state["connected"] = False
                    self._state["last_error"] = type(exc).__name__
            finally:
                self._close_reader()
                with self._lock:
                    self._state["connected"] = False
            if self._stop.is_set():
                break
            if self.max_attempts and attempt >= int(self.max_attempts):
                with self._lock:
                    self._state["running"] = False
                    self._state["reconnecting"] = False
                self._notify_status()
                break
            delay = backoff_delay(attempt, self.base_backoff_s,
                                  self.max_backoff_s, self.jitter)
            with self._lock:
                self._state["backoff_s"] = round(delay, 3)
                self._state["reconnecting"] = True
            self._notify_status()
            self._wait(delay)
        with self._lock:
            self._state["running"] = False
            self._state["reconnecting"] = False
        self._notify_status()


class FeedManager:
    """Registry of real-time feeds attached to an app."""

    def __init__(self) -> None:
        self.feeds: dict[str, RealtimeFeed] = {}

    def add(self, feed: RealtimeFeed) -> "FeedManager":
        self.feeds[feed.name] = feed
        return self

    def status(self) -> dict[str, dict[str, Any]]:
        return {name: feed.status() for name, feed in self.feeds.items()}

    def reconnect(self, name: str | None = None) -> bool:
        if name is not None and name not in self.feeds:
            return False
        targets = [self.feeds[name]] if name is not None else list(self.feeds.values())
        for feed in targets:
            feed.reconnect()
        return True

    def stop_all(self) -> None:
        for feed in self.feeds.values():
            feed.stop()

