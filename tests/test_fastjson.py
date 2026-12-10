"""Endpoints encode their own JSON (fastjson.py): the bytes must be what FastAPI's own encoding gave."""
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi.encoders import jsonable_encoder
from starlette.responses import JSONResponse

import tests.base  # noqa: F401  (puts backend/ on the path)
from app.fastjson import respond


class SameJson(unittest.TestCase):
    def test_same_bytes_as_fastapi(self):
        for v in [
            {"a": Decimal("1.50"), "b": Decimal("3"), "c": Decimal("0.00"), "d": date(2026, 12, 10),
             "e": datetime(2026, 12, 10, 9, 30, tzinfo=timezone.utc), "f": None, "g": [1, "ўзбек", True, 2.5]},
            [{"x": {1: "int key"}}, ()],
            {date(2026, 1, 1): "date key"},                       # json.dumps refuses it: falls back
            "plain",
        ]:
            self.assertEqual(respond(v).body, JSONResponse(jsonable_encoder(v)).body, v)
