"""Free hosting (Render) puts the server to sleep after 15 minutes without visitors; the next visitor then waits
about a minute. With KEEP_AWAKE=1 the server calls its own public address every 10 minutes during working hours
(Tashkent time, Monday to Saturday, 06:00-21:00), so the first visit of the day is instant. The health check
touches no database, so the database still sleeps when idle. Outside those hours the server may sleep.
"""
from __future__ import annotations

import os
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

TASHKENT = timezone(timedelta(hours=5))
EVERY = 10 * 60


def _working(now: datetime) -> bool:
    return now.weekday() < 6 and 6 <= now.hour < 21


def _loop(url: str) -> None:
    while True:
        time.sleep(EVERY)
        if _working(datetime.now(TASHKENT)):
            try:
                urllib.request.urlopen(url, timeout=20).read()
            except Exception:                    # a missed ping only means the server may nap once
                pass


def start() -> None:
    base = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
    if os.getenv("KEEP_AWAKE", "").strip() not in ("1", "true", "yes") or not base.startswith("https://"):
        return
    threading.Thread(target=_loop, args=(f"{base}/api/health",), daemon=True, name="keep-awake").start()
