"""Live updates: a change counter per organization, kept in memory (one worker). Every committed change bumps
the counter of the organization it belongs to; open pages poll /api/changes every few seconds and redraw when
the number moves. The poll touches no database, so an idle open tab lets the database sleep.
"""
from __future__ import annotations

import itertools
import threading
import time

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

_BASE = int(time.time() * 1000)          # a restart changes every number: open pages redraw once
_lock = threading.Lock()
_global = 0                              # changes that belong to no single organization
_per_org: dict[int, int] = {}
_QUIET = {"AuditLog"}                    # the journal alone is not a change anyone needs to see
# sign-in bookkeeping on a user: every login writes these, and redrawing everyone's open page for it made the
# site feel heavy while many people were signing in
_LOGIN_FIELDS = {"failed_logins", "locked_until", "last_login_at"}


def _only_login_bookkeeping(obj) -> bool:
    if type(obj).__name__ != "User":
        return False
    changed = {a.key for a in inspect(obj).attrs if a.history.has_changes()}
    return bool(changed) and changed <= _LOGIN_FIELDS


@event.listens_for(Session, "after_flush")
def _collect(session: Session, _ctx) -> None:
    orgs = session.info.setdefault("live_orgs", set())
    for obj in itertools.chain(session.new, session.dirty, session.deleted):
        if type(obj).__name__ in _QUIET or (obj in session.dirty and _only_login_bookkeeping(obj)):
            continue
        org = getattr(obj, "org_id", None)
        if org is None:
            doc = getattr(obj, "document", None)          # lines and signature steps belong to a document
            org = getattr(doc, "org_id", None)
        orgs.add(org if org is not None else "*")


@event.listens_for(Session, "after_commit")
def _bump(session: Session) -> None:
    global _global
    orgs = session.info.pop("live_orgs", None)
    if not orgs:
        return
    with _lock:
        for org in orgs:
            if org == "*":
                _global += 1
            else:
                _per_org[org] = _per_org.get(org, 0) + 1


@event.listens_for(Session, "after_rollback")
def _forget(session: Session) -> None:
    session.info.pop("live_orgs", None)


def version(org_id: int) -> str:
    with _lock:
        return f"{_BASE}.{_global}.{_per_org.get(org_id, 0)}"
