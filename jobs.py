"""Lightweight background job queue (stdlib only).

Jobs are recorded in SQLite (durable status/progress/result) and run by
an in-process worker pool when enabled (start_live). With zero workers
jobs run inline in the requesting thread — deterministic for tests and
simple deployments. Handlers receive (payload, progress_cb) where
progress_cb(done, total) persists progress for status polling.
"""
import queue as _queue
import threading
import time


class JobQueue:
    def __init__(self, store, workers=0, metrics=None):
        self.store = store
        self.handlers = {}
        self._q = _queue.Queue()
        self._threads = []
        self.metrics = metrics
        self.workers = max(0, int(workers or 0))

    def register(self, kind, fn):
        self.handlers[kind] = fn

    def start(self):
        for i in range(self.workers):
            t = threading.Thread(target=self._loop, daemon=True,
                                 name=f"job-worker-{i}")
            t.start()
            self._threads.append(t)
        return self

    def _loop(self):
        while True:
            job_id = self._q.get()
            try:
                self._run(job_id)
            finally:
                self._q.task_done()

    def enqueue(self, user_id, kind, payload=None):
        if kind not in self.handlers:
            raise ValueError(f"unknown job kind: {kind}")
        row = self.store.create_job(user_id, kind, payload or {})
        if self._threads:
            self._q.put(row["id"])
            return self.store.job(row["id"])
        self._run(row["id"])
        return self.store.job(row["id"])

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
