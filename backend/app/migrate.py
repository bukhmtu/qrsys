"""Minimal schema upkeep until Alembic is introduced: create missing tables and add missing columns.

Only additive changes are handled (new tables, new columns). A new column gets the model's scalar default as its
database default, so existing rows receive a sensible value. Renames, type changes and drops need a real migration.
"""
from __future__ import annotations

import logging

from sqlalchemy import inspect, literal, text
from sqlalchemy.engine import Engine

log = logging.getLogger("qrsys.migrate")


def upgrade(engine: Engine, base) -> list[str]:
    base.metadata.create_all(engine)
    insp = inspect(engine)
    added: list[str] = []
    with engine.begin() as conn:
        for table in base.metadata.sorted_tables:
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                ddl = f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(dialect=engine.dialect)}'
                default = col.default.arg if col.default is not None and col.default.is_scalar else None
                if default is not None:
                    value = literal(default).compile(dialect=engine.dialect, compile_kwargs={"literal_binds": True})
                    ddl += f" DEFAULT {value}"
                    if not col.nullable:
                        ddl += " NOT NULL"
                conn.execute(text(ddl))
                added.append(f"{table.name}.{col.name}")
        renamed = rename_roles(conn)
    if added:
        log.warning("schema: added columns %s", ", ".join(added))
    if renamed:
        log.warning("roles: %s", renamed)
    return added


def rename_roles(conn) -> dict:
    """Roles merged in the workflow (e.g. requester + receiver -> station_head) are renamed in stored rows."""
    from .workflow import ROLE_RENAMES
    out = {}
    for old, new in ROLE_RENAMES.items():
        for table in ("users", "signature_steps"):
            n = conn.execute(text(f"UPDATE {table} SET role = :new WHERE role = :old"), {"new": new, "old": old}).rowcount
            if n:
                out[f"{table}.{old}"] = f"{new} ({n})"
    return out
