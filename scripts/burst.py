#!/usr/bin/env python3
"""Burst drill: 200 predictions through the proxy, concurrency 1 then 20.

Standard library only. Usage:
    python3 scripts/burst.py [base_url]
Defaults to http://localhost:8090 and the compose laptop key;
override with PULSE_API_KEY in the environment.
"""

import json
import math
import os
import statistics
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
API_KEY = os.environ.get("PULSE_API_KEY", "laptop-dev-key")
REQUESTS = 200

PAYLOAD = json.dumps(
    {
        "route_id": "111",
        "stop_id": "110",
        "direction_id": "Inbound",
        "scheduled": "2026-06-16T08:10:00",
        "time_point_order": 5,
        "point_type": "Midpoint",
        "standard_type": "Schedule",
    }
).encode()


def one_request() -> tuple[int, float]:
    """Send one prediction; return (status code, seconds taken)."""
    request = urllib.request.Request(
        f"{BASE_URL}/predict",
        data=PAYLOAD,
        headers={"Content-Type": "application/json", "X-API-Key": API_KEY},
        method="POST",
    )
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            response.read()
            return response.status, time.perf_counter() - start
    except urllib.error.HTTPError as error:
        return error.code, time.perf_counter() - start


def run(concurrency: int) -> None:
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        wall_start = time.perf_counter()
        results = list(pool.map(lambda _: one_request(), range(REQUESTS)))
        wall = time.perf_counter() - wall_start

    successes = sum(1 for status, _ in results if status == 200)
    latencies_ms = sorted(seconds * 1000 for _, seconds in results)
    median_ms = statistics.median(latencies_ms)
    p95_ms = latencies_ms[math.ceil(0.95 * len(latencies_ms)) - 1]
    throughput = REQUESTS / wall

    print(
        f"concurrency={concurrency} requests={REQUESTS} "
        f"success={successes}/{REQUESTS} "
        f"median_ms={median_ms:.2f} p95_ms={p95_ms:.2f} "
        f"throughput_rps={throughput:.2f}"
    )


if __name__ == "__main__":
    one_request()  # warm-up, not counted
    run(1)
    run(20)
