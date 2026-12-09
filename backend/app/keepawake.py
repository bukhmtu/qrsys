"""Free hosting (Render) puts the server to sleep after 15 minutes without visitors; the next visitor then waits
up to a minute while it starts again. With KEEP_AWAKE=1 the server calls its own public address every 10 minutes,
day and night: a sleeping server cannot wake itself, so pinging only in working hours still left the first visit of
every morning cold. One always-on service fits the free plan's 750 hours a month (31 days = 744 hours).
The health check touches no database, so the database still sleeps when idle and uses no compute hours.
"""
from __future__ import annotations

import os
import threading
import time
import urllib.request

EVERY = 10 * 60
STATE = {"pings": 0, "last": None}


def _loop(url: str) -> None:
    while True:
        time.sleep(EVERY)
        try:
            urllib.request.urlopen(url, timeout=20).read()
            STATE["pings"] += 1
            STATE["last"] = int(time.time())
        except Exception:                        # a missed ping only means the server may nap once
            pass


def start() -> None:
    base = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
    if os.getenv("KEEP_AWAKE", "").strip() not in ("1", "true", "yes") or not base.startswith("https://"):
        return
    STATE["on"] = True
    threading.Thread(target=_loop, args=(f"{base}/api/health",), daemon=True, name="keep-awake").start()
