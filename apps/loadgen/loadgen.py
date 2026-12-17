"""Steady, realistic traffic generator for the demo services.

Uses only the Python standard library so the container stays tiny and has no
dependency drift. Traffic is weighted across read, checkout, and slow paths so
dashboards show a healthy mix of successes, latency, and occasional failures.
"""

from __future__ import annotations

import json
import os
import random
import signal
import sys
import threading
import time
import urllib.error
import urllib.request

TARGET_URL = os.getenv("TARGET_URL", "http://checkout-api:8000").rstrip("/")
INTERVAL_SECONDS = float(os.getenv("LOADGEN_INTERVAL_SECONDS", "0.35"))
CONCURRENCY = max(1, int(os.getenv("LOADGEN_CONCURRENCY", "2")))
TIMEOUT_SECONDS = float(os.getenv("LOADGEN_TIMEOUT_SECONDS", "5"))
STATS_EVERY_SECONDS = float(os.getenv("LOADGEN_STATS_EVERY_SECONDS", "30"))

# (weight, method, path, payload)
WORKLOAD = [
    (48, "GET", "/api/products", None),
    (40, "POST", "/api/checkout", {"product_id": None}),
    (5, "GET", "/api/slow", None),
    (7, "GET", "/health", None),
]

STOP = threading.Event()
STATS_LOCK = threading.Lock()
TOTALS = {"requests": 0, "errors": 0, "slow": 0}
STARTED_AT = time.time()


def choose_request() -> tuple[str, str, dict | None]:
    total = sum(weight for weight, *_ in WORKLOAD)
    pick = random.uniform(0, total)
    upto = 0.0
    for weight, method, path, payload in WORKLOAD:
        upto += weight
        if pick <= upto:
            return method, path, payload
    return WORKLOAD[0][1], WORKLOAD[0][2], WORKLOAD[0][3]


def send_once() -> None:
    method, path, payload = choose_request()
    if payload is not None:
        payload = {k: (random.choice([1, 2, 3, 4]) if k == "product_id" else v) for k, v in payload.items()}
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"User-Agent": "observability-loadgen/1.0", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"{TARGET_URL}{path}", data=data, headers=headers, method=method)
    error = False
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            response.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        error = True
    with STATS_LOCK:
        TOTALS["requests"] += 1
        if error:
            TOTALS["errors"] += 1
        if path == "/api/slow":
            TOTALS["slow"] += 1


def worker(index: int) -> None:
    while not STOP.is_set():
        send_once()
        jitter = random.uniform(0.75, 1.25)
        STOP.wait(INTERVAL_SECONDS * jitter)


def reporter() -> None:
    while not STOP.wait(STATS_EVERY_SECONDS):
        with STATS_LOCK:
            snapshot = dict(TOTALS)
        elapsed = max(1.0, time.time() - STARTED_AT)
        print(
            json.dumps(
                {
                    "event": "loadgen_stats",
                    "target": TARGET_URL,
                    "requests": snapshot["requests"],
                    "errors": snapshot["errors"],
                    "rps": round(snapshot["requests"] / elapsed, 2),
                }
            ),
            flush=True,
        )


def main() -> int:
    def handle_stop(signum: int, _frame: object) -> None:
        print(json.dumps({"event": "loadgen_stopping", "signal": signum}), flush=True)
        STOP.set()

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)
    print(
        json.dumps(
            {
                "event": "loadgen_started",
                "target": TARGET_URL,
                "interval_seconds": INTERVAL_SECONDS,
                "concurrency": CONCURRENCY,
            }
        ),
        flush=True,
    )
    threads = [threading.Thread(target=worker, args=(i,), daemon=True, name=f"load-{i}") for i in range(CONCURRENCY)]
    for thread in threads:
        thread.start()
    reporter_thread = threading.Thread(target=reporter, daemon=True, name="reporter")
    reporter_thread.start()
    while not STOP.is_set():
        STOP.wait(1.0)
    for thread in threads:
        thread.join(timeout=TIMEOUT_SECONDS + 1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
