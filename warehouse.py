"""Streaming warehouse export (CSV) with row counts and SHA-256 checksums (6.6)."""
import csv
import hashlib
from pathlib import Path


def export_csv_stream(rows, out_path, cols):
    h = hashlib.sha256()
    count = 0
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(cols)
        for r in rows:
            w.writerow([r.get(c, "") for c in cols])
            count += 1
    h.update(Path(out_path).read_bytes())
    return {"rows": count, "sha256": h.hexdigest(), "path": str(out_path)}
