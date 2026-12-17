# AGENTS.md — instructions for coding agents

This file is the contract for any AI coding agent (or new contributor) working in
this repository. Read it fully before touching code, then read the GitHub issue
you are implementing.

**Prime directives**

1. **Do not break existing behaviour.** This is a running product with real user
   data. Tests + `scripts/smoke.py` are the proof; nothing ships red.
2. **Additive schema only.** New tables/columns via `CREATE TABLE IF NOT EXISTS`
   / `ALTER TABLE ... ADD COLUMN`. Never drop, rename or rewrite user data.
3. **Model changes are A/B gated.** No weight/interval/feature/model change ships
   without an origins-matched experiment and a recorded verdict.
4. **One issue → one PR → one version tag.** No drive-by refactors.
5. **No secrets or user data in commits.** Never commit `stock.db`, `.env`,
   `backups/`, credentials, tokens or broker keys.

---

## 1. What this project is

A local-first stock tracker (US + India + crypto/forex/futures/indices/ETFs)
built with Python 3.12 + Flask + SQLite, vanilla JS frontend, no build step.
It is deliberately dependency-light and runs offline in simulated mode.

Data sources: Yahoo Finance (delayed), official NSE/BSE bhavcopy EOD files, and
BYOK broker quotes (Zerodha/Upstox/Dhan/Alpaca) using the user's own keys.

## 2. Repository map

| File | Responsibility |
|---|---|
| `app.py` | Flask app factory `create_app(...)`, every route, scheduler hooks, BYOK endpoints, digest/screener, job API. ~5.8k lines — search before adding. |
| `market.py` | `MarketEngine`, `UNIVERSE` (3,100+ symbols), simulated price generation, lazy caches, `dated_closes` / `dated_ohlcv`, market hours. |
| `prediction.py` | Ensemble model, walk-forward `_backtest`, `SHRINK_BY_BUCKET`, `INTERVAL_SCALE`, conformal blend, `predict_symbol`, `monte_carlo_fan`, `MODEL_VERSION`. |
| `backtest.py` | `_simulate` (close-based), `_simulate_ohlc` (limit/SL/TP/trailing/commission), `_finalize`, DSL `eval_strategy_expr` / `eval_strategy_script`, walk-forward + optimisers. |
| `tracking.py` | Accuracy scoring, calibration, `portfolio_backtest`, `paper_summary` (corp-action aware), broker CSV/XLSX import, `_corp_adjusted_trades`. |
| `fundamentals.py` | Yahoo fundamentals/financials/quarterly/insider/holders/corp actions, options chains + OI snapshots, SQLite caches. |
| `realdata.py` | `PriceCache`, Yahoo fetchers, adjusted-close scaling (`_scaled_ohlc`, `_rows_from_frame`), bhavcopy parsers (`parse_bhavcopy_csv`, `parse_bse_bhavcopy_csv`, `import_bhavcopy`). |
| `brokerdata.py` | BYOK providers, Fernet encryption (key = SHA256 of `app.secret_key`), masking, `BrokerError`. |
| `jobs.py` | `JobQueue`: durable SQLite job records, in-process workers, inline mode when `workers=0`. Handlers are `fn(payload, progress)`. |
| `alerts.py` | Alert evaluation helpers (price, formula, strategy, OI). |
| `auth.py` | Registration/login, session handling, decorators. |
| `db.py` | `Store`: schema/migrations and all persistence. Add methods here for new tables. |
| `planner.py` | Financial planner calculations. |
| `templates/` (26 files) | Server-rendered pages; each page's JS is usually inline or in `static/js`. |
| `static/js`, `static/css`, `static/sw.js` | Frontend, PWA shell. No bundler — edit files directly. |
| `scripts/smoke.py` | Offline end-to-end check on a throwaway DB. Must pass before any PR/tag. |
| `scripts/ab_*.py` | A/B experiments with recorded SHIP/REJECT verdicts in their docstrings. |
| `tests/test_*.py` | 44 unittest modules. See §4 for fast vs slow. |

Entry points: `python app.py` (dev), `app:app` (gunicorn), `create_app(...)` for
tests.

## 3. Environment and commands

Windows development shell is PowerShell. Use the project venv:

```powershell
python -m venv .venv                    # once
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python app.py                           # dev server on :5000
python -m unittest tests.test_prediction
python scripts/smoke.py                 # offline, throwaway DB
```

CI runs on Ubuntu (`python 3.12`). Keep commands portable — no PowerShell-only
syntax in Python files, no POSIX-only paths in code.

**Environment variables**

| Variable | Default | Purpose |
|---|---|---|
| `STOCK_MARKET_MODE` | `auto` | `simulated` / `auto` / `real` |
| `STOCK_DB_PATH` | `stock.db` | SQLite file path |
| `STOCK_SECRET_KEY` | dev value | Session signing + BYOK encryption root. Required in production. |
| `STOCK_WORKER_THREADS` | `2` when live | Job queue worker count |
| `STOCK_BACKUP_DIR` | `backups` | Backup output directory |

**Shell limits:** commands time out around 900s. Split long runs into chunks;
prefer targeted suites over the full discovery.

## 4. Testing policy (read this before running anything)

Two tiers:

- **Fast gate** (CI, required): 23 suites listed in
  `.github/workflows/tests.yml` + `scripts/smoke.py`. ~159 tests, ~2 min
  locally. Add a suite here only if it runs offline in seconds.
- **Slow/full** (nightly `full-tests` workflow, pre-release local run):
  everything else via `python -m unittest discover -s tests`.

Known-slow suites — **do not** put these in the PR gate and do not wait on them
casually:

| Suite | Rough time | Why |
|---|---|---|
| `test_tracking`, `test_infra` | > 200s each | Universe-wide simulations / server lifecycle |
| `test_app` (digest test), `test_digest_snapshots`, `test_screener` | minutes cold | `/api/digest` and screener forecast all 3,100+ symbols |
| `test_correlations`, `test_earnings`, `test_dividends`, `test_fundamentals`, `test_options`, `test_reports` | 80–180s | Large fixtures / repeated model fits |
| `test_news`, `test_prediction_cache`, `test_signal_flips`, `test_watchlist_groups` | 70–95s | Bulk prediction loops |

When you touch a module, run its targeted test module first, then the fast gate:
the 23 suites + smoke. Paste both results in the PR.

Test helpers: `create_app(db_path=<temp>, market=MarketEngine(),
start_live=False, auth_required=False)`, `JobQueue(store, workers=0)` (inline,
deterministic), injected `opener`/`fetcher`/`bhavcopy_fetcher` for network code.
**Never** let tests hit the network.

## 5. Picking up and finishing an issue

1. Open `ROADMAP.md` / tracker issue **#38**. Choose an item whose
   **Depends on** issues are merged.
2. Comment **"I am working on this"** on the issue (the `claim` workflow assigns
   you and adds `status:in-progress`).
3. Branch from latest `main` using the branch name in the issue body.
4. Implement, tick every acceptance checkbox in the issue, keep the thread
   updated.
5. Run targeted tests + `scripts/smoke.py`. Open the PR using the template,
   with `Closes #<issue>` and the commands you ran.
6. **Do not** tag releases or push to `main` directly; the maintainer merges and
   tags. If asked to release, follow §8.

Stanford rule: if an acceptance criterion is ambiguous, ask in the issue before
inventing behaviour.

## 6. Implementation standards

### Database (`db.py`)

- Add schema in the existing `CREATE TABLE IF NOT EXISTS` block; migrations are
  additive and idempotent (they run on every start).
- Expose typed `Store` methods next to related ones (`create_*`, `*_for_user`)
  and scope every user-owned row by `user_id`.
- Use `self._connect()` context manager; parameterised SQL only.
- Serialise JSON columns with `json.dumps`, tolerate bad/legacy values.

### Routes (`app.py`)

- Follow the existing section comments and naming (`api_*`).
- Validate input → return `jsonify(error="..."), 400/404`; provider/network
  failures → `502`.
- New routes must be added to the route table used by `/api/docs`
  (`("Group", "METHOD", "/path", "description")` tuples) — `tests.test_api_docs`
  fails otherwise.
- Auth: use the existing decorators; `auth_required=False` is test-only.
- Heavy work belongs in a job (`job_queue.enqueue`) or a background thread with
  state for polling — never block a request for minutes.

### Model (`prediction.py`)

- Keep `MODEL_VERSION` in sync when behaviour changes (currently
  `v7-conformal-blend-intervals`).
- Preserve `predict_symbol`'s output contract: `predictions` list with
  `horizon_days`, `predicted_price`, `change_pct`, `low`, `high`.
- Never remove the sigma-based floor/ceiling; conformal widths are clamped to
  `[0.25x, 4x]` of the sigma halfwidth.
- Cache: `_pred_cache` (900s TTL) + `store.get_cached_prediction`. Invalidate
  when the model changes.

### Backtest / tracking

- Any execution-realism change must be gated by an explicit flag or documented
  default and covered by a hand-calculated replay test.
- Corporate actions: reuse `tracking._corp_adjusted_trades` logic; never
  double-adjust already-adjusted bars.

### Frontend

- No build step. Edit templates/static directly, keep vanilla JS.
- Reuse existing CSS variables/classes; check the page on a narrow viewport.
- Server-rendered data should stay escaped; never inject raw payloads into HTML.

### Background jobs (`jobs.py`)

- Register a handler: `job_queue.register("kind", fn)` where
  `fn(payload, progress)` returns a JSON-serialisable dict.
- Report progress with `progress(done, total)`; record failures by raising —
  the queue stores the error.
- With `workers=0` (tests) jobs run inline; keep handlers idempotent.

## 7. The A/B gate (mandatory for model work)

Any change to weights, intervals, regimes, features, model versions or
calibration must ship with `scripts/ab_<topic>.py` that:

1. Uses **identical origins** for baseline and candidate (same symbols, same
   grid, same train/test split — copy the harness from an existing script).
2. Reports per-horizon metrics (coverage error for intervals, RMSE/directional
   accuracy for point forecasts).
3. Records the verdict in the module docstring, including rejections.
4. Only then changes production constants; otherwise the issue closes with the
   REJECT verdict and **no code change**.

Use the existing keep rule as the default bar: win on ≥3 of 4 horizons **and**
≥2pts aggregate improvement. Never tune on the test half.

## 8. Release checklist (maintainer only)

1. Fast gate green + `scripts/smoke.py` green.
2. Bump `README.md` heading to `## Release vX.Y` and add one paragraph.
3. Update the "Verified by …" test count if it changed.
4. `git tag -a vX.Y -m "..."`, push `main` and the tag.
5. Confirm `git ls-remote origin refs/tags/vX.Y`, clean tree, port 5000 free.

## 9. Known pitfalls

- **Port 5000** must be free before/after verification runs; stop dev servers.
- **Full test discovery is slow** (digest/screener forecast the whole universe).
  Do not "fix" CI by adding it back to the PR gate.
- **Universe size assumptions**: 3,100+ symbols, currencies include JPY/CHF/SEK/
  NOK. Never assert "only USD/INR" in filters.
- **Bhavcopy**: BSE rows resolve by normalised `SC_NAME`; `parse_bse_bhavcopy_csv`
  alone leaves `date=None` (the fetcher fills it); NSE wins symbol conflicts.
- **BYOK**: tokens expire (Zerodha/Upstox daily); never log or return unmasked
  credentials; Dhan needs a per-symbol `security_ids` map.
- **MCX symbols** (`MCXGOLD`, `MCXSILVER`, `MCXCRUDE`, `MCXNGAS`, `MCXCOPPER`) map
  to Yahoo `*1.NS` best-effort — always allow the simulated fallback.
- **Windows encoding**: write files UTF-8; em dashes in PowerShell console may
  look mangled but the bytes are fine.
- **Shell sessions die** on long/background jobs; write progress to a file and
  chunk work (≤900s per command).
- Git prints CRLF warnings for templates — harmless, do not rewrite line endings.
- **Partial groundwork already exists**: `Dockerfile` + `docker-compose.yml`
  (roadmap #25) and `scripts/backup.py` (roadmap #24, no encryption/checksums
  yet). Verify and extend; do not rebuild from scratch.

## 10. Definition of done (PR)

- [ ] Linked issue's acceptance checklist fully ticked.
- [ ] Targeted tests added/updated and green; fast gate + smoke green.
- [ ] Additive schema only; no unrelated files in the diff.
- [ ] Docs updated (`README.md`, `templates/learn.html`, `ROADMAP.md`) when
      behaviour/config changes.
- [ ] A/B verdict recorded for any model/parameter change.
- [ ] PR body: `Closes #N`, what changed, verification commands and results.
- [ ] Review requested from @GOPAL715; CI `tests` green.

## 11. Quick reference

```powershell
# targeted work
python -m unittest tests.test_backtest
# fast gate (mirrors CI)
python -m unittest tests.test_alerts tests.test_api_docs tests.test_api_keys `
  tests.test_audit tests.test_auth tests.test_backtest tests.test_brokerdata `
  tests.test_compare tests.test_formula_alerts tests.test_import_export `
  tests.test_jobs tests.test_market_status tests.test_notification_prefs `
  tests.test_notifications tests.test_paper_trades tests.test_planner `
  tests.test_prediction tests.test_realdata tests.test_settings `
  tests.test_strategy_alerts tests.test_stream tests.test_webhooks tests.test_webpush
python scripts/smoke.py
# model experiment
python scripts/ab_weight_exponent.py
```
