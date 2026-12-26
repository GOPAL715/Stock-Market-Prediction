"""Streaming warehouse exports (CSV) with incremental checksums, manifests and
retention cleanup (6.6 / issue #35).

Exports are written incrementally (never loading the full result in memory) and
the SHA-256 is updated with exactly the bytes written, so it can be verified
against the file. Each export gets a ``<name>.manifest.json`` sidecar with the
row count, checksum, column list and schema version.
"""
import csv
import hashlib
import io
import json
import os
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = 1

# Stable column sets (PII such as user_id/note is deliberately excluded).
EXPORT_SCHEMAS = {
    "prices": ("symbol", "date", "open", "high", "low", "close", "volume"),
    "predictions": ("id", "symbol", "as_of_date", "horizon_days", "base_price",
                    "predicted_price", "signal", "confidence", "source"),
    "trades": ("id", "symbol", "side", "qty", "price", "source", "created_at"),
}


def _row_values(row, cols):
    if isinstance(row, dict) or hasattr(row, "keys"):
        return [row[c] if c in row.keys() else "" for c in cols]
    return list(row)


def export_csv_stream(rows, out_path, cols, schema_version=SCHEMA_VERSION):
    """Stream ``rows`` to ``out_path``, hashing incrementally as we write.

    Returns {rows, sha256, path, bytes, columns, schema_version}. The file is
    replaced atomically only after a successful write.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    digest = hashlib.sha256()
    count = 0
    total_bytes = 0
    cols = list(cols)
    try:
        with open(tmp_path, "w", newline="", encoding="utf-8") as f:
            def write_line(values):
                nonlocal total_bytes
                buf = io.StringIO()
                csv.writer(buf, lineterminator="\n").writerow(values)
                data = buf.getvalue().encode("utf-8")
                f.write(data.decode("utf-8"))
                digest.update(data)
                total_bytes += len(data)

            write_line(cols)
            for row in rows:
                write_line(_row_values(row, cols))
                count += 1
        os.replace(tmp_path, out_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return {"rows": count, "sha256": digest.hexdigest(), "path": str(out_path),
            "bytes": total_bytes, "columns": cols,
            "schema_version": schema_version}


def export_query(conn, sql, params, out_path, cols, schema_version=SCHEMA_VERSION):
    """Stream a SQLite query straight into an export without buffering rows."""
    cursor = conn.execute(sql, params or ())
    return export_csv_stream(cursor, out_path, cols, schema_version=schema_version)


def manifest_path(out_dir, name):
    return Path(out_dir) / f"{name}.manifest.json"


def write_manifest(out_dir, name, info, created_at=None):
    """Persist the export metadata sidecar next to the CSV."""
    manifest = {
        "name": name,
        "rows": info["rows"],
        "sha256": info["sha256"],
        "bytes": info.get("bytes"),
        "columns": info.get("columns"),
        "schema_version": info.get("schema_version", SCHEMA_VERSION),
        "created_at": created_at or datetime.now().isoformat(timespec="seconds"),
        "file": Path(info["path"]).name,
    }
    path = manifest_path(out_dir, name)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def cleanup_exports(out_dir, keep=5, name_prefixes=None):
    """Delete old export CSV/manifest pairs, never the newest of each prefix.

    ``keep`` is the number of newest files to retain per prefix. Returns the
    list of removed file names.
    """
    out_dir = Path(out_dir)
    if not out_dir.exists():
        return []
    keep = max(1, int(keep))
    groups = {}
    for path in out_dir.iterdir():
        if not path.is_file() or path.suffix not in (".csv", ".json"):
            continue
        if path.name.endswith(".manifest.json"):
            prefix = path.name[:-len(".manifest.json")]
        elif path.suffix == ".csv":
            prefix = path.name.split("-")[0]
        else:
            continue
        if name_prefixes is not None and prefix not in name_prefixes:
            continue
        groups.setdefault(prefix, []).append(path)
    removed = []
    for prefix, files in groups.items():
        files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
        # Keep the newest `keep` CSV files and their manifests.
        newest = [p for p in files if p.suffix == ".csv"][:keep]
        keep_names = {p.name for p in newest}
        keep_names.add(f"{prefix}.manifest.json")  # current manifest is unique
        for path in files:
            if path.name not in keep_names:
                path.unlink()
                removed.append(path.name)
    return sorted(removed)

