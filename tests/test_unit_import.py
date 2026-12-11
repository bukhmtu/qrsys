"""Re-importing 1C's list of units keeps a short name that was set by hand, and follows 1C's name otherwise."""
from sqlalchemy import select

from tests.base import ApiTest
from app.db import SessionLocal
from app.importer import Ctx, import_units
from app.models import Unit, User


class UnitReimport(ApiTest):
    def run_import(self, rows):
        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.username == "material.buxgalter"))
            import_units(Ctx(db, user), [["Наименование", "Код"], *rows], commit=True)
            db.commit()

    def unit(self, code):
        with SessionLocal() as db:
            return db.scalar(select(Unit).where(Unit.code == code))

    def test_hand_set_short_name_survives(self):
        self.run_import([["РЖУТЕСТ1", "T-0001"], ["РЖУТЕСТ2", "T-0002"]])
        with SessionLocal() as db:
            u = db.scalar(select(Unit).where(Unit.code == "T-0001"))
            u.short_name = "Test bo'limi (РЖУТЕСТ1)"
            db.commit()
        self.run_import([["РЖУТЕСТ1", "T-0001"], ["РЖУТЕСТ2 (новое)", "T-0002"]])
        self.assertEqual(self.unit("T-0001").short_name, "Test bo'limi (РЖУТЕСТ1)")
        self.assertEqual(self.unit("T-0001").name, "РЖУТЕСТ1")
        self.assertEqual(self.unit("T-0002").short_name, "РЖУТЕСТ2 (новое)")
