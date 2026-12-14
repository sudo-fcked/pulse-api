"""Measure /predict round-trip latency through the mapped container port.

Usage: PULSE_API_KEY=... python scripts/measure_latency.py [base_url] [n]
Sends one warm-up request, then n sequential requests, and reports the
median and 95th percentile round trip plus the latency_ms the service
reports for encode + forward pass alone.
"""

import os
import statistics
import sys
import time

import httpx

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
N = int(sys.argv[2]) if len(sys.argv) > 2 else 200
PAYLOAD = {
    "route_id": "111",
    "stop_id": "110",
    "direction_id": "Inbound",
    "scheduled": "2026-06-16T08:10:00",
    "time_point_order": 5,
    "point_type": "Midpoint",
    "standard_type": "Schedule",
}
HEADERS = {"X-API-Key": os.environ.get("PULSE_API_KEY", "")}


def main():
    round_trips_ms = []
    service_ms = []
    with httpx.Client(base_url=BASE_URL, timeout=10.0, trust_env=False) as client:
        client.post("/predict", json=PAYLOAD, headers=HEADERS)  # warm-up
        for _ in range(N):
            start = time.perf_counter()
            response = client.post("/predict", json=PAYLOAD, headers=HEADERS)
            round_trips_ms.append((time.perf_counter() - start) * 1000.0)
            response.raise_for_status()
            service_ms.append(response.json()["latency_ms"])
    round_trips_ms.sort()
    p95 = round_trips_ms[int(0.95 * len(round_trips_ms)) - 1]
    print(f"requests: {N}")
    print(f"round trip median: {statistics.median(round_trips_ms):.2f} ms")
    print(f"round trip p95: {p95:.2f} ms")
    print(f"service latency_ms median: {statistics.median(service_ms):.2f} ms")


if __name__ == "__main__":
    main()
