"""Backup of all QRSYS data into one zip: backups/qrsys_YYYY-MM-DD_HHMM.zip

Contents: the database (SQLite: a consistent online copy, safe while the server runs; PostgreSQL: pg_dump in custom
format, pg_dump must be on PATH), asset photos, and the secret key (backend/data/.secret_key). The secret key is
needed to read the stored passwords after a restore, so keep backups where only administrators can read them.

Settings (environment or .env): BACKUP_DIR (default <project>/backups), BACKUP_KEEP (newest files kept, default 30).
Usage: python deploy/backup.py      (backup.cmd does the same; schedule it with deploy/schedule_backup.cmd)
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import app  # noqa: E402,F401  (loads .env)
from app.config import DATA_DIR, DATABASE_URL  # noqa: E402

DB_FILES = ("qrsys.db", "qrsys.db-wal", "qrsys.db-shm", "qrsys.db-journal")


def sqlite_copy(src: Path, dst: Path) -> None:
    con = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    out = sqlite3.connect(dst)
    try:
        con.backup(out)                                   # online backup API: consistent even during writes
        ok = out.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise RuntimeError(f"integrity check of the copy failed: {ok}")
    finally:
        out.close()
        con.close()


def pg_dump(url: str, dst: Path) -> None:
    url = url.replace("postgresql+psycopg://", "postgresql://").replace("postgresql+psycopg2://", "postgresql://")
    subprocess.run(["pg_dump", "--format=custom", "--no-owner", f"--file={dst}", url], check=True)


def main() -> int:
    out_dir = Path(os.getenv("BACKUP_DIR") or ROOT / "backups")
    keep = max(int(os.getenv("BACKUP_KEEP", "30")), 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    target = out_dir / f"qrsys_{stamp}.zip"
    with tempfile.TemporaryDirectory() as tmp:
        if DATABASE_URL.startswith("sqlite"):
            src = Path(DATABASE_URL.split("sqlite:///", 1)[1])
            db_copy, db_name = Path(tmp, "qrsys.db"), "qrsys.db"
            sqlite_copy(src, db_copy)
        elif DATABASE_URL.startswith("postgresql"):
            db_copy, db_name = Path(tmp, "qrsys.pgdump"), "qrsys.pgdump"
            pg_dump(DATABASE_URL, db_copy)
        else:
            print(f"Unsupported DATABASE_URL: {DATABASE_URL.split(':', 1)[0]}", file=sys.stderr)
            return 1
        partial = target.with_suffix(".part")
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(db_copy, db_name)
            for f in sorted(DATA_DIR.rglob("*")):
                if f.is_file() and f.name not in DB_FILES:
                    z.write(f, f.relative_to(DATA_DIR).as_posix())
            z.writestr("BACKUP.txt", f"QRSYS backup {datetime.now():%Y-%m-%d %H:%M}\n"
                                     f"database: {db_name}\nrestore: see README.md, section 'Backups'\n")
        partial.replace(target)
    old = sorted(out_dir.glob("qrsys_*.zip"))[:-keep]
    for f in old:
        f.unlink()
    print(f"OK  {target}  ({target.stat().st_size / 1024 / 1024:.1f} MB)" + (f", removed {len(old)} old" if old else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
