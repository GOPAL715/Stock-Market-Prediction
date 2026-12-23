# Performance profile

This report is a reproducible baseline for the hot read paths. It is intended
to make later performance changes measurable rather than to define a production
SLO. The benchmark uses `MarketEngine(mode="simulated")`, a temporary SQLite
database, Flask's test client, and no network or broker credentials.

Run it with:

```powershell
python scripts/bench_hot_queries.py 3 --profile-limit 20
```

Use `--full-universe` when comparing production-scale simulated behavior. The
default six-symbol sample keeps local runs bounded while still exercising US,
India, and crypto paths.

## Baseline — 2026-12-23

Command: `python scripts/bench_hot_queries.py 3 --profile-limit 20`  
Environment: Python 3.12, simulated market, six symbols, temporary SQLite  
The timed requests run in one app instance, so later endpoints can benefit from
caches populated by earlier ones. The cProfile section below runs each endpoint
cold in an isolated app instance.

| Endpoint | p50 | p95 | max | payload |
|---|---:|---:|---:|---:|
| `/api/stocks?market=ALL` | 3.058 ms | 16.704 ms | 16.704 ms | 3,148 B |
| `/api/screener?market=ALL` | 24.529 ms | 15,525.295 ms | 15,525.295 ms | 8,645 B |
| `/api/digest?horizon=30` | 8.318 ms | 8.508 ms | 8.508 ms | 958 B |
| `/api/stocks/AAPL/prediction?horizon=30` | 0.554 ms | 0.741 ms | 0.741 ms | 12,278 B |

An isolated cold digest profile includes prediction-log backfill. In the timed
sequence, the full screener populates the prediction caches before digest runs,
so the digest p95 shown above is warm rather than a cold-start latency.

## Issue #98 — list payload projection — 2026-12-23

The same command and six-symbol simulated fixture were run before and after
projecting `/api/stocks` onto the fields consumed by the list, search, and alert
JavaScript. The projection reduced the response body without changing the
detail or chart endpoint contracts. p95 timing is small-sample and noisy here;
the payload-size reduction is the intended result.

| Measurement | Before | After | Change |
|---|---:|---:|---:|
| `/api/stocks?market=ALL` p95 | 16.995 ms | 17.828 ms | +4.9% |
| `/api/stocks?market=ALL` payload | 3,148 B | 2,238 B | -28.9% |

Command: `python scripts/bench_hot_queries.py 3 --profile-limit 5`
Environment: Python 3.12, simulated market, six symbols, temporary SQLite,
current branch after the issue #98 projection.

## cProfile hotspots

The script profiles one cold request per endpoint and sorts by cumulative time.
The most relevant application frames from the same run were:

- Stocks: `app_runtime.py:2087(api_stocks)` → `market.py:833(list_all)` →
  `market.py:682(get)` / `market.py:378(_daily_closes)`.
- Screener: `app_runtime.py:3287(api_screener)` →
  `app_runtime.py:1913(get_prediction)` →
  `app_runtime.py:1760(enrich_sector_relative)` →
  `tracking.py:1387(multi_timeframe)`; SQLite `execute` calls are also visible.
- Digest: `tracking.py:73(backfill)`, `db.py:824(log_predictions)`,
  `app_runtime.py:1163(build_digest_payload)`,
  `app_runtime.py:1138(sector_leaders)`, and
  `app_runtime.py:1913(get_prediction)`.
- Prediction: `app_runtime.py:1913(get_prediction)`,
  `app_runtime.py:1760(enrich_sector_relative)`,
  `app_runtime.py:3800(cached_relative_accuracy)`, and
  `tracking.py:1387(multi_timeframe)`.

These are measurement results only; no production constants or model behavior
were changed as part of this benchmark issue.
