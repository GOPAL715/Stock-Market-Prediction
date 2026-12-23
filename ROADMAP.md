# Roadmap — Tier 2 to Tier 6

Tier 1 shipped in `v1.51`–`v1.54` (BYOK broker quotes, NSE/BSE bhavcopy import,
conformal-blend intervals in model `v7`, durable job queue).

Every remaining item is a GitHub issue, numbered **in execution order**. The
tracker is [#38](https://github.com/GOPAL715/Stock-Market-Prediction/issues/38).
Pick the first unclaimed item whose dependencies are merged, claim it, ship it
as a PR.

**Rules that apply to every item**

- Additive schema only — never destructive migrations.
- Targeted tests + `python scripts/smoke.py` before opening a PR.
- Model/weight/interval/parameter changes are **A/B gated**: same data origins,
  script committed under `scripts/` with a recorded SHIP or REJECT verdict.
  A losing experiment closes the issue with the verdict and changes nothing.
- One issue = one PR. No unrelated files in the diff.

Issue #103 selected a full workspace data boundary with membership-based
sharing. The additive migration and per-table isolation follow-ups are listed
in `docs/workspaces.md`.

Legend: **S** ≈ 1 sprint · **M** ≈ 2–3 sprints · **L** ≈ 4+ sprints.

---

## Tier 2 — Analytics & realism

| # | Item | Effort | Depends on | Ship gate |
|---|---|---|---|---|
| #1 | [2.1] Regime-conditional ensemble weights | S | — | A/B ≥3/4 horizons + ≥2pts gain |
| #2 | [2.2] Parameterised walk-forward strategies | M | #1 | OOS-only ranking, no lookahead |
| #3 | [2.3] ML residual model on the ensemble | L | #1, #2 | Beat ensemble RMSE out-of-sample |
| #4 | [2.4] Margin, bracket/OCO, gap-through stops | M | — | Hand-calculated replays match |
| #5 | [2.5] Options OI time-series charts | S | — | API contract + max-pain fixture |
| #6 | [2.6] Portfolio risk: VaR, correlation, beta | M | #3, #4 | VaR coverage within 5pts |
| #7 | [2.7] Shareable strategy JSON | S | #2 | Round-trip fidelity |

## Tier 3 — Reach & operations

| # | Item | Effort | Depends on | Ship gate |
|---|---|---|---|---|
| #8 | [3.1] Touch / mobile UX pass | M | — | No desktop regression, device matrix |
| #9 | [3.2] Scheduled screener digests | S | — | Golden-file + idempotent per day |
| #10 | [3.3] Telegram alerts channel | S | — | Injected transport, masked token |
| #11 | [3.4] Public read-only share links | M | #7 | Expiry/tamper tests, no PII |
| #12 | [3.5] Optional Postgres backend | L | #11 | Store suite passes on both engines |
| #13 | [3.6] Plans and Stripe sandbox billing | L | #10, #12 | Server-side gates, verified webhooks |

## Tier 4 — Depth & explainability

| # | Item | Effort | Depends on | Ship gate |
|---|---|---|---|---|
| #14 | [4.1] Forecast explainability | M | #3 | Attribution sums to predicted delta |
| #15 | [4.2] Grounded local-LLM narratives (opt-in) | M | #14 | Guardrail rejects invented numbers |
| #16 | [4.3] Options greeks, IV rank, skew | L | #5 | Greeks within 1e-6 of fixtures |
| #17 | [4.4] Fundamentals: segments + peers | M | — | Deterministic peers, graceful gaps |
| #18 | [4.5] Scenario / stress simulator | M | #6 | Reproducible, documented assumptions |
| #19 | [4.6] Event-driven backtests | M | #4 | Split/dividend fixtures match |
| #20 | [4.7] Seasonality (significance-gated) | S | #2 | Random walks never surface |
| #21 | [4.8] Market breadth dashboard | S | — | Fixture match, <2s cached |

## Tier 5 — Platform hardening

| # | Item | Effort | Depends on | Ship gate |
|---|---|---|---|---|
| #22 | [5.1] Observability | M | — | Metrics shape + secrets redaction |
| #23 | [5.2] Security hardening | M | — | Abuse tests: 429, CSRF 403 |
| #24 | [5.3] Encrypted backup / restore | M | #22 | Verified restore on scratch copy |
| #25 | [5.4] Docker + one-command deploy | M | #12, #24 | Cold boot from empty volume |
| #26 | [5.5] Multi-user workspaces + roles | L | #13 | Cross-tenant access denied |
| #27 | [5.6] Append-only audit log | M | #26 | Tampering detected |
| #28 | [5.7] Performance pass | M | #22 | Before/after p95 documented |
| #29 | [5.8] API versioning + Python client | M | #28 | v1 aliases + SDK smoke |

## Tier 6 — Scale & ecosystem

| # | Item | Effort | Depends on | Ship gate |
|---|---|---|---|---|
| #30 | [6.1] Data-provider plugin interface | L | #17 | Two reference plugins pass contract |
| #31 | [6.2] Outbound webhooks | M | #22 | Signed + retried + dead-letter |
| #32 | [6.3] Offline-first PWA | L | #8 | Airplane-mode flows, conflict policy |
| #33 | [6.4] i18n + multi-currency reporting | L | #11 | FX fixture reconciliation |
| #34 | [6.5] Tax reporting (IN + US-style) | L | #4, #33 | Golden files per jurisdiction |
| #35 | [6.6] Warehouse export (Parquet/CSV) | M | #28 | Counts + checksums, bounded memory |
| #36 | [6.7] Horizontal scale | L | #12, #28, #31 | Load test at N× concurrency |
| #37 | [6.8] Public API keys + quotas | M | #29, #23 | Boundary quota test, rotation |

---

## Out of scope (permanent)

Paid market-data licences · broker order execution · community/marketplace ·
native apps. Share links stay read-only snapshots to respect the marketplace
exclusion.

## Suggested starting set

`#1 → #2 → #5` — low risk, reuse existing code (prediction grid, optimizer, OI
snapshots), and #1 is the only one that can move measured accuracy.

## Continuous lane

1. A/B experiment loop for every model idea — verdict recorded in `scripts/`.
2. Smoke + targeted suites before every tag; README release note updated.
3. Data honesty checks: bhavcopy vs Yahoo divergence, cache staleness alarms.
4. Upstox read-only integration (follow-up to PR #77): verify live OAuth, official
   instrument identities, V3 candles, streams and Indian index option chains
   against a connected account; A/B gate before any forecast-source change.
