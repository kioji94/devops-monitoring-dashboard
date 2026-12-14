#!/usr/bin/env python3
"""Generate steady traffic against the demo app.

python scripts/loadgen.py --duration 300 --rps 4
"""

import argparse
import random
import threading
import time
from collections import Counter

import stacklib

MIX = [("/api/orders", 60), ("/api/checkout", 30), ("/api/report", 10)]


def run_load(stop, rps=4.0, workers=6, duration=None, base=None):
    """Send traffic until `stop` is set (or `duration` seconds pass). Returns Counter of statuses."""
    base = base or stacklib.URLS["app"]
    paths = [p for p, w in MIX for _ in range(w)]
    results, lock = Counter(), threading.Lock()
    deadline = time.time() + duration if duration else None
    period = workers / rps

    def worker():
        rng = random.Random()
        while not stop.is_set() and (deadline is None or time.time() < deadline):
            started = time.time()
            try:
                status, _ = stacklib.http("GET", base + rng.choice(paths), timeout=15)
            except Exception:  # noqa: BLE001 - connection refused during outages is expected
                status = "conn_error"
            with lock:
                results[status] += 1
            stop.wait(max(0.0, period - (time.time() - started)))

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=int, default=300, help="seconds")
    parser.add_argument("--rps", type=float, default=4.0)
    args = parser.parse_args()
    print(dict(run_load(threading.Event(), rps=args.rps, duration=args.duration)))
