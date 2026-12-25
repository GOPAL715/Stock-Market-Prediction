# NIFTY Intelligence v1.0 — Execution Roadmap & Contributor Guide

This document is the step-by-step execution plan for building **NIFTY Intelligence v1.0** on top of this repository.
Follow the phases **in order**, one issue per branch and one focused PR per issue.

---

## Non-Negotiable Rules

1. **Read-only / paper only:** Never place real broker orders from tests, smoke scripts, or development code.
2. **No silent simulated data:** Simulated prices must never enter real NIFTY prediction history or accuracy metrics.
3. **Immutable predictions:** Once a prediction snapshot is saved, never overwrite its original forecast. Monitoring events and outcomes are stored separately.
4. **Additive database changes only:** Use `CREATE TABLE IF NOT EXISTS` and `ALTER TABLE ... ADD COLUMN`. Never drop, rename, or rewrite user data.
5. **Mandatory A/B gate for model changes:** Any change to weights, intervals, regimes, or `MODEL_VERSION` requires an origins-matched out-of-sample script (`scripts/ab_*.py`) with a recorded `SHIP` or `REJECT` verdict before changing production constants.
6. **Offline tests:** All unit/API tests must use injected transports/fixtures and never hit live networks.
7. **PR workflow:** Branch from `main` (`codex/<short-description>`), run targeted tests + fast CI gate + `python scripts/smoke.py`, open a draft PR with `Closes #<issue>`, and request review from `@GOPAL715`. Do not merge or push directly to `main`.

---

## Execution Order (Issues #173 – #179)

| Order | Issue | Phase | Owner | Dependencies |
|---|---|---|---|---|
| 1 | [#173](https://github.com/GOPAL715/Stock-Market-Prediction/issues/173) | **Phase 01: Data Reliability & Upstox Intraday Feed** | Friend (code), You (verify quotes) | None |
| 2 | [#174](https://github.com/GOPAL715/Stock-Market-Prediction/issues/174) | **Phase 02: Financial Logic & Regime Engine** | You (finance rules), Friend (code) | #173 |
| 3 | [#175](https://github.com/GOPAL715/Stock-Market-Prediction/issues/175) | **Phase 03: Intraday Prediction Workflow & Immutable Snapshots** | Joint | #174 |
| 4 | [#176](https://github.com/GOPAL715/Stock-Market-Prediction/issues/176) | **Phase 04: Live Monitoring & Outcome Evaluation** | Friend (code), You (validate) | #175 |
| 5 | [#177](https://github.com/GOPAL715/Stock-Market-Prediction/issues/177) | **Phase 05: NIFTY Dashboard UI (6 Sections)** | Friend (code), You (review) | #176 |
| 6 | [#178](https://github.com/GOPAL715/Stock-Market-Prediction/issues/178) | **Phase 06: Historical Validation (Mandatory A/B Gate)** | Joint | #177 |
| 7 | [#179](https://github.com/GOPAL715/Stock-Market-Prediction/issues/179) | **Phase 07: 20-Day Live Paper Audit** | Joint | #178 |

---

## How to Work on an Issue

1. **Sync `main` and create a branch:**
   ```powershell
   git checkout main
   git pull origin main
   git checkout -b codex/nifty-phase-01
   ```
2. **Implement only that issue's scope** (see `AGENTS.md` for module contracts).
3. **Verify locally before opening a PR:**
   ```powershell
   python -m unittest tests.test_<module>
   python scripts/smoke.py
   ```
   Also run `ruff check .` and `node --check` on any modified `static/js/*.js` files.
4. **Open a Draft PR** referencing `Closes #<issue_number>` and paste the exact test commands and results.
5. **Request review** from `@GOPAL715`.
