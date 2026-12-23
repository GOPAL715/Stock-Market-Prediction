"""Backup / restore the SQLite database.

Usage:
  python scripts/backup.py [--db stock.db] [--outdir backups] [--encrypt]
  python scripts/backup.py --restore backups/stock-20261212-120000.db [--db stock.db] [--overwrite]
  python scripts/backup.py --restore backups/stock-20261212-120000.db.enc --encrypt [--overwrite]

Backups use SQLite's online-backup API (safe while the server runs).
Restore overwrites the target DB only with --overwrite — stop the server first.
--encrypt uses STOCK_SECRET_KEY (Fernet) and writes a .sha256 checksum sidecar.
"""
import argparse
import os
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


def restore(db_path, source, overwrite=False):
    if Path(db_path).exists() and not overwrite:
        raise SystemExit(f"Refusing to overwrite existing database {db_path} "
                         "(pass --overwrite to replace it)")
    # A normal path is portable on Windows and Ubuntu; the URI form treats the
    # drive-letter colon as part of the URI and can fail on Windows runners.
    conn = sqlite3.connect(str(source))
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()
    if ok != "ok":
        raise SystemExit(f"Backup integrity check failed ({ok}): {source}")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, db_path)
    print(f"Restored {source} -> {db_path} (stop the server before restoring)")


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
    Path(dst_path).parent.mkdir(parents=True, exist_ok=True)
    Path(dst_path).write_bytes(raw)
    return sha


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="stock.db")
    ap.add_argument("--outdir", default="backups")
    ap.add_argument("--restore", metavar="FILE",
                    help="restore this backup file instead of creating one")
    ap.add_argument("--encrypt", action="store_true",
                    help="encrypt/decrypt with STOCK_SECRET_KEY (Fernet)")
    ap.add_argument("--overwrite", action="store_true",
                    help="allow --restore to replace an existing database")
    args = ap.parse_args(argv)
    secret = os.environ.get("STOCK_SECRET_KEY", "")
    if args.restore:
        src = Path(args.restore)
        if not src.exists():
            raise SystemExit(f"No such backup file: {src}")
        if args.encrypt:
            if not secret:
                raise SystemExit("STOCK_SECRET_KEY is required with --encrypt")
            sha_file = src.with_suffix(src.suffix + ".sha256")
            expected = sha_file.read_text(encoding="utf-8").strip() if sha_file.exists() else None
            import tempfile
            fd, tmp_name = tempfile.mkstemp(suffix=".db")
            os.close(fd)
            tmp = Path(tmp_name)
            try:
                restore_backup(src, tmp, secret, expected_sha256=expected)
                restore(Path(args.db), tmp, overwrite=args.overwrite)
            finally:
                tmp.unlink(missing_ok=True)
        else:
            restore(Path(args.db), src, overwrite=args.overwrite)
    else:
        if not Path(args.db).exists():
            raise SystemExit(f"Database not found: {args.db}")
        dest = backup(Path(args.db), Path(args.outdir))
        if args.encrypt:
            if not secret:
                raise SystemExit("STOCK_SECRET_KEY is required with --encrypt")
            enc = dest.with_suffix(dest.suffix + ".enc")
            sha = encrypt_backup(dest, enc, secret)
            enc.with_suffix(enc.suffix + ".sha256").write_text(sha + "\n", encoding="utf-8")
            dest.unlink()
            print(f"Encrypted backup written: {enc} (sha256 {sha})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
