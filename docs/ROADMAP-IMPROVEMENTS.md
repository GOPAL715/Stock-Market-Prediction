# Improvement roadmap

Ordered by dependency and return. Each phase ships independently and ends
green (targeted tests + fast gate + `scripts/smoke.py`). Every item is tracked
as a GitHub issue labelled `improvement`.

Effort: **S** ≈ ½–1 day · **M** ≈ 2–3 days · **L** ≈ 1 week.

## Phase 0 — Safety net (before refactors)

| Issue | Task | Effort | Done when |
|---|---|---|---|
| #81 | `ruff` + `node --check` + coverage threshold in CI | S | New CI steps green |
| #82 | Commit `.env.example`, ignore `.idea/` | S | Clean `git status` on a fresh clone |

Baseline: run the fast gate and record its duration/coverage before changing
anything.

## Phase 1 — Decompose `app.py`

Goal: `app.py` < 800 lines with identical routes and responses.

| Issue | Task | Effort |
|---|---|---|
| #83 | `web/` package, shared helpers, docs blueprint pilot | M |
| #84 | Move account routes | M |
| #85 | Move broker routes | M |
| #86 | Move portfolio/paper routes | M |
| #87 | Move backtest/strategy routes | M |
| #88 | Move predictions/market routes | L |

Rules: one blueprint per commit, run the fast gate after each move, and let
`tests.test_api_docs` be the contract test. No URL changes.

## Phase 2 — Verify the optional backends

| Issue | Task | Effort | Done when |
|---|---|---|---|
| #89 | Postgres service in CI + fix parity findings | M | Parity test executes (no skip) |
| #90 | Redis service in CI for the queue adapter | S | Redis adapter tested for real |
| #91 | SQLite WAL + `busy_timeout` | S | Two-writer concurrency test passes |
| #92 | Docker compose cold-boot smoke test | M | CI boots the stack and hits `/api/health` |

## Phase 3 — Frontend test harness

| Issue | Task | Effort |
|---|---|---|
| #93 | Playwright harness + first smoke test | M |
| #94 | PWA offline/outbox/conflict browser test | M |
| #95 | Chart touch gestures browser test | M |

Done when the browser suite runs headless in CI in under ~5 minutes.

## Phase 4 — Performance

| Issue | Task | Effort |
|---|---|---|
| #96 | Benchmark screener/digest/prediction + profile report | M |
| #97 | Screener/digest cache with invalidation | M |
| #98 | Payload trimming with contract tests | M |

Every change is measured before/after on identical data, recorded in
`docs/perf.md`.

## Phase 5 — Production hardening

| Issue | Task | Effort |
|---|---|---|
| #99 | HTTPS docs + Secure cookie + HSTS | S |
| #100 | Shared (Redis) rate limiter | M |
| #101 | Scheduled encrypted backups + restore drill | M |
| #102 | Health readiness + graceful shutdown | S |

## Phase 6 — Workspaces decision

| Issue | Task | Effort |
|---|---|---|
| #103 | Decide membership-only vs full data scoping | S (decision) |

If full scoping is chosen, follow-ups add additive `workspace_id` columns,
backfill rows into the default workspace, and add one cross-tenant test per
scoped table.

## Phase 7 — Model rigor

| Issue | Task | Effort |
|---|---|---|
| #104 | A/B baselines + calibration + cost-aware evaluation | M |
| #105 | Data-quality freshness indicators | M |

## Milestones

- **M1** (Phase 0 + 1): clean architecture, stronger CI.
- **M2** (Phase 2 + 3): verified optional backends, real frontend tests.
- **M3** (Phase 4 + 5): faster and production-ready.
- **M4** (Phase 6 + 7): scaling model and data quality.

## Priority summary

If only three things get done: **split `app.py`** (#83–#88), **add ruff and
coverage to CI** (#81), and **run the Postgres/Redis parity tests in CI**
(#89, #90) — the highest long-term return for the least risk.
