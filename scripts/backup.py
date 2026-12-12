"""Backup / restore the SQLite database.

Usage:
  python scripts/backup.py [--db stock.db] [--outdir backups]
  python scripts/backup.py --restore backups/stock-20261212-120000.db [--db stock.db]

Backups use SQLite's online-backup API (safe while the server runs).
Restore overwrites the target DB — stop the server first.
"""
import argparse
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path


def backup(db_path, outdir):
    src = sqlite3.connect(db_path)
    try:
        outdir.mkdir(parents=True, exist_ok=True)
        dest = outdir / f"stock-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    print(f"Backup written: {dest}")
    return dest


def restore(db_path, source):
    conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()
    if ok != "ok":
        raise SystemExit(f"Backup integrity check failed ({ok}): {source}")
    shutil.copyfile(source, db_path)
    print(f"Restored {source} -> {db_path} (stop the server before restoring)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="stock.db")
    ap.add_argument("--outdir", default="backups")
    ap.add_argument("--restore", metavar="FILE",
                    help="restore this backup file instead of creating one")
    args = ap.parse_args(argv)
    if args.restore:
        if not Path(args.restore).exists():
            raise SystemExit(f"No such backup file: {args.restore}")
        restore(Path(args.db), Path(args.restore))
    else:
        if not Path(args.db).exists():
            raise SystemExit(f"Database not found: {args.db}")
        backup(Path(args.db), Path(args.outdir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
