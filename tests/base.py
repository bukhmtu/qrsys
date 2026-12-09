"""Shared test setup: a throw-away SQLite database seeded with the demo data, and an API client.

Import this module before anything from `app`: it points DATABASE_URL at a temporary file first.
Run all tests with run_tests.cmd (or: python -m unittest discover -s tests -t .).

To run the same tests on PostgreSQL, set TEST_DATABASE_URL to an empty database whose name contains "test"
(e.g. .../qrsys_test): every table there is dropped before and after the run.
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_tmp = tempfile.mkdtemp(prefix="qrsys-test-")
_pg = os.environ.get("TEST_DATABASE_URL", "").strip()
if _pg and "test" not in _pg.rsplit("/", 1)[-1].split("?")[0]:
    raise SystemExit("TEST_DATABASE_URL must name a database containing 'test': its tables are dropped")
os.environ["DATABASE_URL"] = _pg or f"sqlite:///{Path(_tmp, 'test.db').as_posix()}"
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["PASSWORD_PATTERN"] = "{login}1"
os.environ.setdefault("SIGNATURE_MODE", "internal")
sys.path.insert(0, str(ROOT / "backend"))
warnings.filterwarnings("ignore", category=DeprecationWarning)

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app import models  # noqa: E402,F401

if _pg:
    Base.metadata.drop_all(engine)

from app.main import app  # noqa: E402

client = TestClient(app)
client.__enter__()          # runs startup: create tables, seed demo data


def _cleanup():
    client.__exit__(None, None, None)
    if _pg:
        Base.metadata.drop_all(engine)
    engine.dispose()
    shutil.rmtree(_tmp, ignore_errors=True)


atexit.register(_cleanup)
_tokens: dict[str, str] = {}


def auth(username: str, password: str | None = None) -> dict:
    """Bearer header for a user (password defaults to the pattern login + "1")."""
    key = f"{username}:{password}"
    if key not in _tokens:
        r = client.post("/api/auth/login", json={"username": username, "password": password or username + "1"})
        assert r.status_code == 200, (username, r.status_code, r.text)
        _tokens[key] = r.json()["token"]
    return {"Authorization": "Bearer " + _tokens[key]}


def forget(username: str) -> None:
    for k in [k for k in _tokens if k.startswith(username + ":")]:
        del _tokens[k]


class ApiTest(unittest.TestCase):
    c = client
    default_user = "admin"          # who calls the API when a test does not say

    def get(self, path, user=None, status=200):
        r = self.c.get("/api" + path, headers=auth(user or self.default_user))
        self.assertEqual(r.status_code, status, r.text)
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r

    def post(self, path, body=None, user=None, status=200):
        r = self.c.post("/api" + path, headers=auth(user or self.default_user), json=body if body is not None else {})
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def patch(self, path, body, user=None, status=200):
        r = self.c.patch("/api" + path, headers=auth(user or self.default_user), json=body)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    # helpers
    def warehouses(self):
        return {u["short_name"]: u for u in self.get("/units") if u["kind"] == "warehouse"}

    def stock_qty(self, warehouse_id, nomenclature_id):
        rows = self.get(f"/stock?warehouse_id={warehouse_id}", user="bosh.buxgalter")["rows"]
        return next((float(r["qty"]) for r in rows if r["nomenclature"]["id"] == nomenclature_id), 0.0)

    def sign(self, doc_id, user, status=200, **body):
        return self.post(f"/documents/{doc_id}/sign", body, user=user, status=status)

    def storekeeper_for(self, warehouse_id):
        """Login of a storekeeper bound to this warehouse (created on first use; password = login + "1")."""
        for u in self.get("/users", user="admin"):
            if u["role"] == "storekeeper" and u["is_active"] and (u["unit"] or {}).get("id") == warehouse_id:
                return u["username"]
        r = self.post("/users", {"full_name": f"Omborchi {warehouse_id}", "role": "storekeeper",
                                 "unit_id": warehouse_id}, user="admin")
        return r["user"]["username"]
