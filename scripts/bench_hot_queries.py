"""Hot-path benchmark: uncached vs TTLCache-cached /api/stocks list.

Runs on identical in-memory market data (same MarketEngine, same query),
alternating uncached and cached calls, and reports p50/p95 milliseconds.
Usage: python scripts/bench_hot_queries.py [iterations]

Recorded run (10 iterations, 3212 rows, identical data):
  uncached p50=14.624ms p95=5410.061ms (cold first call dominates p95)
  cached   p50=1.767ms  p95=4.756ms
"""
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from market import MarketEngine  # noqa: E402
from perf import TTLCache  # noqa: E402


def pct(values, p):
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((p / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


def main(iterations=20):
    market = MarketEngine(mode="simulated")
    cache = TTLCache(maxsize=64, ttl_s=3.0)
    key = ("", "change_pct", "desc", "ALL")
    raw, cached = [], []
    for _ in range(iterations):
        t0 = time.perf_counter()
        rows = market.list_all(query=key[0], sort=key[1], order=key[2], market=key[3])
        raw.append((time.perf_counter() - t0) * 1000)
        cache.set(key, rows)
        t0 = time.perf_counter()
        hit = cache.get(key)
        if hit is None or len(hit) != len(rows):
            raise SystemExit("cache miss during benchmark")
        cached.append((time.perf_counter() - t0) * 1000)
    print(f"rows={len(rows)} iterations={iterations}")
    for label, values in (("uncached", raw), ("cached", cached)):
        print(f"{label:8s} p50={statistics.median(values):.3f}ms "
              f"p95={pct(values, 95):.3f}ms max={max(values):.3f}ms")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
