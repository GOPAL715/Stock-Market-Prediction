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


def _fernet_for(secret):
    import base64
    import hashlib
    from cryptography.fernet import Fernet
    key = base64.urlsafe_b64encode(hashlib.sha256(str(secret).encode("utf-8")).digest())
    return Fernet(key)


def encrypt_backup(src_path, dst_path, secret):
    """Encrypt src_path to dst_path with Fernet and return plaintext SHA-256."""
    import hashlib
    from pathlib import Path
    raw = Path(src_path).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    Path(dst_path).write_bytes(_fernet_for(secret).encrypt(raw))
    return sha


def restore_backup(enc_path, dst_path, secret, expected_sha256=None):
    """Decrypt enc_path to dst_path and verify SHA-256 if provided."""
    import hashlib
    from pathlib import Path
    raw = _fernet_for(secret).decrypt(Path(enc_path).read_bytes())
    sha = hashlib.sha256(raw).hexdigest()
    if expected_sha256 and sha != expected_sha256:
        raise ValueError(f"Checksum mismatch: expected {expected_sha256}, got {sha}")
    Path(dst_path).write_bytes(raw)
    return sha
