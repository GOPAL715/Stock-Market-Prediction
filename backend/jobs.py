"""Lightweight background job queue (stdlib only).

Jobs are recorded in SQLite (durable status/progress/result) and run by
an in-process worker pool when enabled (start_live). With zero workers
jobs run inline in the requesting thread - deterministic for tests and
simple deployments. Handlers receive (payload, progress_cb) where
progress_cb(done, total) persists progress for status polling.
"""
import queue as _queue
import threading
import time


class JobQueue:
    def __init__(self, store, workers=0, queue_adapter=None, metrics=None):
        self.store = store
        self.handlers = {}
        self._q = _queue.Queue()
        self._threads = []
        # External adapter (e.g. Redis) for multi-process workers; the default
        # in-process queue is unchanged when no adapter is supplied.
        self.adapter = queue_adapter
        self.metrics = metrics
        self.workers = max(0, int(workers or 0))
        self._stop = threading.Event()
        self._accepting = True

    def register(self, kind, fn):
        self.handlers[kind] = fn

    def start(self):
        self._stop.clear()
        self._accepting = True
        for i in range(self.workers):
            t = threading.Thread(target=self._loop, daemon=True,
                                 name=f"job-worker-{i}")
            t.start()
            self._threads.append(t)
        return self

    def _loop(self):
        while not self._stop.is_set():
            if self.adapter is not None:
                job_id = self.adapter.pop(timeout=1.0)
                if job_id is None:
                    continue
                self._run(job_id)
                continue
            try:
                job_id = self._q.get(timeout=0.2)
            except _queue.Empty:
                continue
            if job_id is None:
                self._q.task_done()
                continue
            try:
                self._run(job_id)
            finally:
                self._q.task_done()

    def enqueue(self, user_id, kind, payload=None):
        if not self._accepting:
            raise RuntimeError("job queue is shutting down")
        if kind not in self.handlers:
            raise ValueError(f"unknown job kind: {kind}")
        row = self.store.create_job(user_id, kind, payload or {})
        if self.adapter is not None and self._threads:
            self.adapter.push(row["id"])
            return self.store.job(row["id"])
        if self._threads:
            self._q.put(row["id"])
            return self.store.job(row["id"])
        self._run(row["id"])
        return self.store.job(row["id"])

    def stop(self, timeout=5):
        """Drain accepted jobs and stop workers without dropping queued jobs."""
        self._accepting = False
        if self._threads and self.adapter is None:
            self._q.join()
        elif self._threads and self.adapter is not None:
            deadline = None if timeout is None else time.monotonic() + timeout
            while self.adapter.size():
                if deadline is not None and time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        self._stop.set()
        for _ in self._threads:
            self._q.put(None)
        deadline = None if timeout is None else time.monotonic() + timeout
        for thread in self._threads:
            remaining = None if deadline is None else max(0, deadline - time.monotonic())
            thread.join(remaining)
        self._threads.clear()

    close = stop

    def _run(self, job_id):
        row = self.store.job(job_id)
        if row is None:
            return
        handler = self.handlers.get(row["kind"])
        if handler is None:
            self.store.update_job(job_id, status="error",
                                  error=f"no handler for {row['kind']}")
            return
        self.store.update_job(job_id, status="running")

        def progress(done, total):
            self.store.update_job(job_id, progress_done=int(done),
                                  progress_total=int(total))

        started = time.perf_counter()
        outcome = "error"
        try:
            result = handler(row.get("payload") or {}, progress)
            self.store.update_job(
                job_id, status="done",
                result=result if isinstance(result, dict) else {"result": result})
            outcome = "done"
        except Exception as exc:  # noqa: BLE001 - record and continue
            self.store.update_job(job_id, status="error", error=str(exc))
        finally:
            if self.metrics is not None:
                self.metrics.observe("job_duration_ms",
                                     (time.perf_counter() - started) * 1000)
                self.metrics.inc(f"job_{outcome}_total")
                self.metrics.inc(f"job_kind_{row['kind']}_{outcome}_total")


def format_screener_digest_csv(rows, top_n=10):
    """Format screener rows into a deterministic CSV string.

    Stable column order and rounding make the artifact byte-identical for
    identical inputs, which the golden-file test relies on.
    """
    import csv
    import io

    cols = ("symbol", "name", "market", "price", "change_pct", "score")

    def _num(value, places):
        try:
            return round(float(value or 0.0), places)
        except (TypeError, ValueError):
            return 0.0

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(cols)
    for r in (rows or [])[: int(top_n)]:
        r = r or {}
        writer.writerow([
            str(r.get("symbol") or ""),
            str(r.get("name") or ""),
            str(r.get("market") or ""),
            _num(r.get("price"), 2),
            _num(r.get("change_pct"), 2),
            _num(r.get("score"), 4),
        ])
    return buf.getvalue()


def screener_digest_path(market, day_str, out_dir="backups"):
    from pathlib import Path
    mf = str(market or "ALL").upper()
    return Path(out_dir) / f"screener_digest_{mf}_{day_str}.csv"


def run_screener_digest(payload, progress, scorer=None, out_dir="backups"):
    """Job handler for ``screener_digest``.

    Payload keys: ``market``, ``filters``, ``top_n``, ``channel``, optional
    ``date`` (defaults to today), ``out_dir`` and ``force``.  The handler is
    idempotent per day: if the day's artifact already exists it returns a
    ``skipped`` result without rewriting it.  Errors propagate so the job
    queue records them in the job's ``error`` field.
    """
    import inspect
    from datetime import date as _date

    p = payload or {}
    market_filter = str(p.get("market") or "ALL").upper()
    filters = p.get("filters") if isinstance(p.get("filters"), dict) else {}
    try:
        top_n = max(0, int(p.get("top_n") or 10))
    except (TypeError, ValueError):
        raise ValueError("top_n must be an integer") from None
    channel = str(p.get("channel") or "file").lower()
    day_str = str(p.get("date") or _date.today().isoformat())
    target_dir = p.get("out_dir") or out_dir
    out_path = screener_digest_path(market_filter, day_str, target_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and not p.get("force"):
        progress(1, 1)
        return {
            "status": "skipped", "reason": "already_produced",
            "date": day_str, "market": market_filter,
            "channel": channel, "path": str(out_path),
        }
    if scorer is not None:
        # Support the original 2-arg scorer(market, top_n) and the richer
        # 3-arg scorer(market, filters, top_n).
        try:
            sig = inspect.signature(scorer)
            positional = [x for x in sig.parameters.values()
                          if x.kind in (x.POSITIONAL_ONLY,
                                        x.POSITIONAL_OR_KEYWORD)]
            takes_three = (len(positional) >= 3 or any(
                x.kind == x.VAR_POSITIONAL for x in sig.parameters.values()))
        except (TypeError, ValueError):
            takes_three = True
        rows = scorer(market_filter, filters, top_n) if takes_three \
            else scorer(market_filter, top_n)
    else:
        rows = p.get("rows") or []
    if not isinstance(rows, (list, tuple)):
        raise ValueError("scorer must return a list of rows")
    csv_text = format_screener_digest_csv(rows, top_n=top_n)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(csv_text, encoding="utf-8")
    tmp.replace(out_path)
    progress(1, 1)
    return {
        "status": "written", "date": day_str, "market": market_filter,
        "filters": filters, "top_n": top_n, "channel": channel,
        "count": min(len(rows), top_n), "path": str(out_path),
    }

