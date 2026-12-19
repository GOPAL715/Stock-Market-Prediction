"""Lightweight background job queue (stdlib only).

Jobs are recorded in SQLite (durable status/progress/result) and run by
an in-process worker pool when enabled (start_live). With zero workers
jobs run inline in the requesting thread — deterministic for tests and
simple deployments. Handlers receive (payload, progress_cb) where
progress_cb(done, total) persists progress for status polling.
"""
import queue as _queue
import threading


class JobQueue:
    def __init__(self, store, workers=0):
        self.store = store
        self.handlers = {}
        self._q = _queue.Queue()
        self._threads = []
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

        try:
            result = handler(row.get("payload") or {}, progress)
            self.store.update_job(
                job_id, status="done",
                result=result if isinstance(result, dict) else {"result": result})
        except Exception as exc:  # noqa: BLE001 - record and continue
            self.store.update_job(job_id, status="error", error=str(exc))


def format_screener_digest_csv(rows, top_n=10):
    """Format screener rows into a deterministic CSV string (stable columns & rounding)."""
    import csv
    import io

    cols = ("symbol", "name", "market", "price", "change_pct", "score")
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(cols)
    for r in (rows or [])[: int(top_n)]:
        writer.writerow([
            str(r.get("symbol") or ""),
            str(r.get("name") or ""),
            str(r.get("market") or ""),
            round(float(r.get("price") or 0.0), 2),
            round(float(r.get("change_pct") or 0.0), 2),
            round(float(r.get("score") or 0.0), 4),
        ])
    return buf.getvalue()


def run_screener_digest(payload, progress, scorer=None, out_dir="backups"):
    """Job handler for `screener_digest`: idempotent per day, writes deterministic CSV."""
    from datetime import date as _date
    from pathlib import Path

    p = payload or {}
    market_filter = str(p.get("market") or "ALL").upper()
    top_n = int(p.get("top_n") or 10)
    day_str = str(p.get("date") or _date.today().isoformat())
    target_dir = Path(p.get("out_dir") or out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / f"screener_digest_{market_filter}_{day_str}.csv"
    if out_path.exists() and not p.get("force"):
        progress(1, 1)
        return {"status": "skipped", "reason": "already_produced", "date": day_str, "path": str(out_path)}
    rows = scorer(market_filter, top_n) if scorer else (p.get("rows") or [])
    csv_text = format_screener_digest_csv(rows, top_n=top_n)
    out_path.write_text(csv_text, encoding="utf-8")
    progress(1, 1)
    return {"status": "written", "date": day_str, "count": min(len(rows), top_n), "path": str(out_path)}
