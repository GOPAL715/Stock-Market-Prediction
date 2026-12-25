# Product Scope & Feature Audit (Roadmap Phase 1 — Issue #188)

**Status:** Draft for joint review (Finance/Product: Sarath · Engineering: GOPAL715)  
**Branch:** `codex/188-roadmap-phase-1-audit`  
**Related Issues:** #188 (this audit), #173–#179 (NIFTY Intelligence v1.0), #189–#195 (Roadmap Phases 2–8)

---

## 1. First-Release User & Supported Markets

- **Primary user:** Self-directed retail trader / analyst running the local-first tracker for Indian index and options research (NIFTY, BANKNIFTY, NSE/BSE equities and ETFs), alongside existing multi-asset tracking (US, crypto, forex, futures, indices, ETFs).
- **Supported data modes:**
  - `simulated` — offline deterministic market engine (default fallback for tests and offline use).
  - `auto` — live/delayed Yahoo Finance + official NSE/BSE bhavcopy EOD, falling back to `simulated` when unavailable.
  - `real` — live/delayed external data and optional BYOK broker feeds (Zerodha, Upstox, Dhan, Alpaca).
- **Broker posture:** Strictly **read-only / paper-trading**. No live order placement.

## 2. Explicit Out-of-Scope Items (v1)

- Automated or one-click live broker order execution.
- Guaranteed or point-only price predictions without horizon, timestamp, data source, and uncertainty band.
- Public unauthenticated multi-tenant chart/strategy sharing (tracked separately in #195).
- Unbounded background polling against external broker APIs.

---

## 3. Primary User Workflows

1. **Market Overview & Watchlist:** View live/delayed/simulated quotes with source and freshness status.
2. **NIFTY Intraday Analysis:** Ingest validated intraday candles, compute market regime/signals, record immutable prediction snapshots, monitor invalidation events, and evaluate MFE/MAE outcomes.
3. **Options & Context Inspection:** Inspect option chain/fundamentals, earnings, dividends, and Indian market context alongside price charts.
4. **Strategy Backtesting & Alerts:** Define strategies/alerts, run walk-forward or close/OHLC backtests, and trigger notifications/webhooks.
5. **Paper Audit & Review:** Review historical prediction accuracy, calibration, and 20-day live paper audit logs without mutating past snapshots.

---

## 4. Feature Matrix (NIFTY, BANKNIFTY, and Indian Options)

| Capability | Status | Code | Tests / Scripts | Linked Issue |
|---|---|---|---|---|
| Intraday feed validation & storage (`nifty_feed.py`) | **working** | `nifty_feed.py`, `db.py` | `tests/test_nifty_feed.py` | #173 (Closed · PR #180) |
| Financial logic & regime engine (`nifty_logic.py`) | **working** | `nifty_logic.py` | `tests/test_nifty_logic.py` | #174 (Closed · PR #181) |
| Intraday prediction workflow & immutable snapshots | **working** | `nifty_workflow.py`, `db.py` | `tests/test_nifty_workflow.py` | #175 (Closed · PR #182) |
| Live monitoring events & MFE/MAE outcome evaluation | **working** | `nifty_evaluation.py`, `db.py` | `tests/test_nifty_evaluation.py` | #176 (Closed · PR #183) |
| NIFTY Dashboard UI (6 sections) | **working** | `templates/nifty.html`, `static/js/nifty_dashboard.js` | `tests/test_nifty_dashboard.py` | #177 (Closed · PR #184) |
| Historical validation (A/B gate script) | **working** | `scripts/ab_nifty_intraday.py` | `scripts/ab_nifty_intraday.py` | #178 (Closed · PR #185) |
| 20-day live paper audit (real market sessions) | **incomplete** | `nifty_evaluation.py`, `nifty_workflow.py` | Requires 20 live sessions | #179 (Open) |
| Indian options chain & fundamentals integration | **working** | `fundamentals.py`, `app.py` | `tests/test_options.py`, `tests/test_fundamentals.py` | — |
| BYOK broker adapters (Zerodha, Upstox, Dhan, Alpaca) | **working** | `brokerdata.py`, `app.py` | `tests/test_brokerdata.py` | — |
| BANKNIFTY dedicated intraday pipeline | **missing** | — (only NIFTY modules exist) | — | Future issue (if prioritized) |
| Data provenance & freshness badges across all views | **incomplete** | `market.py`, `realdata.py`, `app.py` | `tests/test_realdata.py`, `tests/test_market_status.py` | #189 (Open) |
| Upgraded chart workspace with Indian market context | **incomplete** | `templates/`, `static/js/` | `tests/test_compare.py` | #190, #191 (Open) |
| Unified indicators, strategies, and backtesting | **incomplete** | `backtest.py`, `app.py` | `tests/test_backtest.py` | #192 (Open) |
| Multi-condition alerts & watchlist scanning | **incomplete** | `app.py`, `db.py` | `tests/test_alerts.py`, `tests/test_formula_alerts.py`, `tests/test_strategy_alerts.py` | #193 (Open) |
| Workspace isolation & production readiness | **incomplete** | `db.py`, `app.py`, `auth.py` | `tests/test_workspace_data_model.py`, `tests/test_auth.py` | #194 (Open) |
| Safe chart & strategy sharing | **missing** | — | — | #195 (Open) |

---

## 5. Top 5 Highest-Priority Gaps for Milestone 1

1. **Market data provenance & freshness (#189)**
   - *User problem:* Users cannot always tell at a glance whether a quote or chart series is simulated, delayed, bhavcopy EOD, or broker-live, or how stale it is.
   - *Measurable acceptance criteria:* Every quote/series payload and UI view surfaces `source`, `timestamp`, and staleness state with unit tests covering simulated, delayed, and stale states.
2. **Chart workspace usability (#190)**
   - *User problem:* Comparing symbols, timeframes, and prediction bands requires jumping across views with limited state persistence.
   - *Measurable acceptance criteria:* Chart workspace persists layout/timeframe selection per user/workspace and renders prediction horizons with uncertainty bands cleanly on desktop and narrow viewports.
3. **Indian market context on charts (#191)**
   - *User problem:* NIFTY/BANKNIFTY and Indian equity traders need index/sector context, option chain cues, and EOD bhavcopy status directly alongside price charts.
   - *Measurable acceptance criteria:* Chart context panel displays linked index/bhavcopy/options metadata without blocking offline/simulated mode.
4. **Unified indicators, strategies, and backtesting (#192)**
   - *User problem:* Indicator parameters, strategy rules, and backtest execution live in separate flows with inconsistent realism defaults.
   - *Measurable acceptance criteria:* Single documented parameter contract shared between indicator previews, strategy alerts, and backtests, with deterministic hand-calculated replay tests.
5. **Multi-condition alerts & watchlist scanning (#193)**
   - *User problem:* Single-threshold alerts create noise and miss compound setups across Indian watchlists.
   - *Measurable acceptance criteria:* Multi-condition alert rules evaluate deterministically against cached/simulated bars with cooldown/deduplication and offline test coverage.

---

## 6. Sign-Off

- [ ] **Finance / Product Owner (Sarath):** Scope and top 5 gaps confirmed.
- [ ] **Engineering Owner (GOPAL715):** Audit links, tests, and compatibility notes confirmed.
