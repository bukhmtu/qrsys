"""Copy every QRSYS table from one database to another, e.g. the local SQLite file to PostgreSQL in the cloud.

    python deploy/copy_db.py --to "postgresql://user:pass@host/db"            (dry run: checks only)
    python deploy/copy_db.py --to "postgresql://user:pass@host/db" --commit   (copies)
    without --to: QRSYS_TARGET_DATABASE_URL from the environment or the project's .env file (keeps the
    password out of the command line and the shell history)
    optional: --from "sqlite:///backend/data/qrsys.db" (default: DATABASE_URL or the local SQLite file)

The target must be empty (no organizations yet): the app's first start there would otherwise seed demo data, so
run this before opening the new site, or point the app at the target only after copying. Rows keep their ids;
PostgreSQL sequences are moved past the copied ids. Text longer than a column allows (SQLite never checks,
PostgreSQL does) is reported in the dry run and stops the copy.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))


def normalize(url: str) -> str:
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def env_file(key: str) -> str | None:
    f = ROOT / ".env"
    if not f.is_file():
        return None
    for line in f.read_text(encoding="utf-8").splitlines():
        k, _, v = line.strip().partition("=")
        if k.strip() == key and v.strip():
            return v.strip().strip('"').strip("'")
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="src", default=os.getenv("DATABASE_URL") or
                    f"sqlite:///{(ROOT / 'backend' / 'data' / 'qrsys.db').as_posix()}")
    ap.add_argument("--to", dest="dst", default=os.getenv("QRSYS_TARGET_DATABASE_URL") or
                    env_file("QRSYS_TARGET_DATABASE_URL"))
    ap.add_argument("--commit", action="store_true")
    a = ap.parse_args()
    if not a.dst:
        print("Target database missing: put QRSYS_TARGET_DATABASE_URL=postgresql://... into .env or pass --to")
        return 2
    host = a.dst.split("@")[-1].split("/")[0]
    print(f"From: {a.src.split('@')[-1]}")
    print(f"To:   {host}")
    print()
    os.environ["DATABASE_URL"] = normalize(a.src)          # app modules read it on import
    from sqlalchemy import String, create_engine, func, inspect, select, text

    from app import models  # noqa: F401  (registers every table)
    from app.db import Base

    src = create_engine(normalize(a.src))
    dst = create_engine(normalize(a.dst))
    tables = Base.metadata.sorted_tables                    # parents before children
    src_tables = set(inspect(src).get_table_names())

    Base.metadata.create_all(dst)
    with dst.connect() as c:
        if c.execute(select(func.count()).select_from(Base.metadata.tables["organizations"])).scalar():
            print("Target already has data (organizations): stopping. Copy into an empty database.")
            return 2

    problems, counts = [], {}
    with src.connect() as s:
        for t in tables:
            if t.name not in src_tables:
                continue
            cols = [c for c in t.columns if c.name in {x["name"] for x in inspect(src).get_columns(t.name)}]
            rows = [dict(r._mapping) for r in s.execute(select(*cols))]
            counts[t.name] = rows
            for col in cols:
                if isinstance(col.type, String) and col.type.length:
                    for r in rows:
                        v = r.get(col.name)
                        if isinstance(v, str) and len(v) > col.type.length:
                            problems.append(f"{t.name}.{col.name} id={r.get('id')}: {len(v)} > {col.type.length}")
    for name, rows in counts.items():
        print(f"{name:28} {len(rows):7}")
    if problems:
        print("\nToo long for the target column:")
        print("\n".join("  " + p for p in problems[:50]))
        return 1
    if not a.commit:
        print("\nDry run OK. Add --commit to copy.")
        return 0
    with dst.begin() as c:
        for t in tables:
            rows = counts.get(t.name)
            if rows:
                for i in range(0, len(rows), 500):
                    c.execute(t.insert(), rows[i:i + 500])
        if dst.dialect.name == "postgresql":
            for t in tables:
                pk = list(t.primary_key.columns)
                if len(pk) == 1 and pk[0].autoincrement in (True, "auto") and pk[0].type.python_type is int \
                        and counts.get(t.name):
                    c.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', '{pk[0].name}'), "
                                   f"(SELECT MAX({pk[0].name}) FROM {t.name}))"))
    print("\nCopied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
