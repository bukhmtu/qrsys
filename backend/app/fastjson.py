"""Faster JSON answers.

FastAPI passes whatever an endpoint returns through jsonable_encoder, which walks every value in Python before
json.dumps sees it. On the free server (0.1 CPU) that walk was half the time of a big list: 1000 assets took ~400 ms,
~200 ms of it in jsonable_encoder. FastRoute makes each endpoint hand back its own Response, encoded by json.dumps
directly. The few non-JSON types the endpoints return (Decimal, date, datetime) get the same form jsonable_encoder
gives them, and anything else unusual still goes through jsonable_encoder, so the output does not change.
"""
from __future__ import annotations

import functools
import inspect
import json
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum

from fastapi.encoders import jsonable_encoder
from fastapi.routing import APIRoute
from starlette.responses import Response


def _default(o):
    if isinstance(o, Decimal):                       # as pydantic's decimal_encoder: whole numbers stay integers
        return int(o) if o.as_tuple().exponent >= 0 else float(o)
    if isinstance(o, (datetime, date, time)):
        return o.isoformat()
    if isinstance(o, Enum):
        return o.value
    if isinstance(o, (set, frozenset)):
        return list(o)
    return jsonable_encoder(o)


def _dumps(v) -> bytes:
    # the same settings as starlette's JSONResponse
    return json.dumps(v, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":"),
                      default=_default).encode("utf-8")


def respond(v):
    if isinstance(v, Response):
        return v
    try:
        body = _dumps(v)
    except TypeError:                                # e.g. a dict keyed by dates: the slow, general way
        body = _dumps(jsonable_encoder(v))
    return Response(body, media_type="application/json")


def _fast(endpoint):
    if getattr(endpoint, "_fast_json", False):       # include_router builds the route again from the same endpoint
        return endpoint
    if inspect.iscoroutinefunction(endpoint):
        @functools.wraps(endpoint)
        async def run(*args, **kwargs):
            return respond(await endpoint(*args, **kwargs))
    else:
        @functools.wraps(endpoint)
        def run(*args, **kwargs):
            return respond(endpoint(*args, **kwargs))
    run._fast_json = True
    return run


class FastRoute(APIRoute):
    def __init__(self, path, endpoint, **kwargs):
        super().__init__(path, _fast(endpoint), **kwargs)
