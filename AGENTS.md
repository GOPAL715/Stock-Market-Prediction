# AGENTS.md — contributor and coding-agent guide

This document is the working contract for contributors and AI coding agents.
Read it before changing code. Then read the GitHub issue, acceptance criteria,
and relevant tests for the work you are about to do.

## 1. Project mission

This is a local-first stock tracker for US, India, crypto, forex, futures,
indices, and ETFs. It uses Python 3.12, Flask, SQLite, vanilla JavaScript, and
no frontend build step. It must run offline in simulated mode.

The product combines delayed Yahoo Finance data, official NSE/BSE bhavcopy EOD
data, and optional BYOK broker data from Zerodha, Upstox, Dhan, and Alpaca.
Users may have real portfolios and credentials. Preserve their data and treat
every external integration as untrusted and failure-prone.

## 2. Non-negotiable rules

1. Do not break existing behavior. Targeted tests, the fast CI gate, and
   scripts/smoke.py are the release proof.
2. Database changes are additive and idempotent only. Add tables with
   CREATE TABLE IF NOT EXISTS and columns with ALTER TABLE ... ADD COLUMN.
   Never drop, rename, or rewrite user data.
3. Model changes require an origins-matched A/B experiment and a recorded SHIP
   or REJECT verdict before production constants change.
4. One issue → one focused PR. Do not include drive-by refactors.
5. Never commit secrets or user data: stock.db, .env, backups/, tokens, broker
   keys, credentials, generated caches, or private exports.
6. Never place broker orders from a test, smoke script, or development change.
   Broker integrations are read-only or paper-trading unless an issue explicitly
   authorizes a separately reviewed execution feature with hard risk controls.
7. Do not push directly to main, tag a release, or merge a PR. The maintainer
   owns merges and releases.

## 3. Start every task with a plan

Before editing:

1. Check repository state:

   ~~~powershell
   git status --short --branch
   git log --oneline --decorate -10
   ~~~

2. Read the tracker issue (#38) or docs/ROADMAP-IMPROVEMENTS.md, locate the issue, and confirm its dependencies are merged.
3. Inspect existing implementations and tests with rg; do not add duplicate
   routes, schema, helpers, or provider abstractions.
4. Write a short plan containing:
   - files to change;
   - behavior and API contracts affected;
   - migration or compatibility impact;
   - targeted tests;
   - risks and rollback strategy.
5. If an acceptance criterion is ambiguous, ask in the issue before inventing
   behavior. Do not silently broaden scope.

Use a branch from current main with the issue's prescribed name. If no name is
prescribed, use codex/<short-description>.

## 4. Repository map

| Area | Primary files | Contract |
|---|---|---|
| Flask app and routes | app.py | App factory, all routes, schedulers, jobs, broker APIs, API docs table |
| Market data | market.py, realdata.py | MarketEngine, universe, simulated fallback, cached OHLC, bhavcopy |
| Forecasting | prediction.py | Ensemble, walk-forward backtest, intervals, cache, MODEL_VERSION |
| Backtesting | backtest.py | Close/OHLC simulation, execution realism, DSL, walk-forward and optimizers |
| Portfolio/tracking | tracking.py | Accuracy, calibration, paper portfolio, corporate actions, imports |
| Fundamentals/options | fundamentals.py | Provider fetchers, caches, financials, options and corporate actions |
| Broker integrations | brokerdata.py | BYOK encryption, masking, quote/provider helpers, broker errors |
| Persistence | db.py | Schema, migrations, Store methods, user scoping |
| Background work | jobs.py | Durable jobs, inline test mode, worker handlers and progress |
| Auth/security | auth.py, app.py | Sessions, API keys, rate limits, CSRF, audit, security headers |
| Frontend | templates/, static/js/, static/css/ | Server-rendered pages and vanilla JS; no bundler |
| Verification | tests/, scripts/smoke.py | Unit/API contracts and offline end-to-end proof |
| Experiments | scripts/ab_*.py | Reproducible model experiments and verdicts |

Search before adding code. app.py is large; find the relevant section and follow
its existing route and comment conventions.

## 5. Local development

Windows development uses PowerShell. Keep Python and paths portable for Ubuntu
CI.

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python app.py
python -m unittest tests.test_prediction
python scripts/smoke.py
~~~

The same workflow runs `ruff check .` using `.ruff.toml`, checks every
`static/js/*.js` file with `node --check`, and runs the fast suite under
`coverage` with a 30% minimum report threshold.

Entry points:

- python app.py — development server on port 5000;
- app:app — production WSGI entry point;
- create_app(...) — deterministic test factory.

Important environment variables:

| Variable | Default | Purpose |
|---|---|---|
| STOCK_MARKET_MODE | auto | simulated, auto, or real |
| STOCK_DB_PATH | stock.db | SQLite database path |
| STOCK_SECRET_KEY | development value | Session signing and BYOK encryption; mandatory in production |
| STOCK_WORKER_THREADS | 2 when live | Job worker count |
| STOCK_BACKUP_DIR | backups | Backup output directory |
| UPSTOX_CLIENT_ID | unset | Upstox OAuth client ID |
| UPSTOX_CLIENT_SECRET | unset | Upstox OAuth client secret; server-only |
| UPSTOX_REDIRECT_URI | callback URL | Registered Upstox OAuth redirect URI |

Never print environment variables containing credentials. Keep port 5000 free
before and after verification.

## 6. Testing and verification

### Fast gate — required for every PR

The exact CI list is authoritative in .github/workflows/tests.yml:

~~~powershell
python -m unittest tests.test_a11y tests.test_alerts tests.test_api_docs tests.test_api_keys tests.test_audit tests.test_auth tests.test_backtest tests.test_brokerdata tests.test_compare tests.test_docker_config tests.test_formula_alerts tests.test_import_export tests.test_jobs tests.test_market_status tests.test_mfa tests.test_notification_prefs tests.test_notifications tests.test_observability tests.test_paper_trades tests.test_planner tests.test_prediction tests.test_realdata tests.test_settings tests.test_strategy_alerts tests.test_stream tests.test_webhooks tests.test_webpush tests.test_workspace_data_model
python scripts/smoke.py
~~~

Run the module-specific test first, then the fast gate. Paste commands and
results into the PR. Tests must be offline: inject fetcher, opener,
bhavcopy_fetcher, or broker transports; never let tests call a real network.

Useful deterministic helpers:

- create_app(db_path=<temp>, market=MarketEngine(), start_live=False,
  auth_required=False);
- JobQueue(store, workers=0) for inline jobs;
- temporary databases, fake transports, and fixed market fixtures.

### Slow suites

Do not add these to the PR gate or wait on them casually:

- test_tracking, test_infra — universe-wide simulation/server lifecycle;
- test_app digest cases, test_digest_snapshots, test_screener — large workloads;
- test_correlations, test_earnings, test_dividends, test_fundamentals,
  test_options, test_reports — large fixtures and repeated model fits;
- test_news, test_prediction_cache, test_signal_flips, test_watchlist_groups —
  bulk prediction loops.

Use python -m unittest discover -s tests only for a planned full/nightly run.

## 7. Implementation standards

### Database and migrations

- Put schema in the existing schema statement block in db.py.
- Make every migration additive, idempotent, and safe on an existing database.
- Add typed Store methods beside related methods.
- Scope every user-owned query by user_id; never trust a client-supplied owner.
- Use self._connect() and parameterized SQL only.
- Serialize JSON with json.dumps; tolerate malformed legacy JSON.
- Test both a fresh database and an existing/legacy database.

### Routes and API contracts

- Follow the api_* naming and section layout in app.py.
- Validate input first and return jsonify(error="..."), 400/404.
- Return provider/network failures as 502; do not leak tokens, secrets, or
  upstream credential details.
- Add every new route to the API docs route table. tests.test_api_docs enforces
  this.
- Use existing authentication and CSRF decorators. auth_required=False is for
  tests only.
- Put long work in JobQueue or a background thread with observable state.
- Preserve existing response fields; add fields rather than silently renaming or
  removing them.

### Broker integrations

- Encrypt tokens at rest with the existing broker mechanism.
- Mask credentials in every response and log.
- Treat expiry, rate limits, stale feeds, malformed payloads, and provider
  outages as normal states.
- Keep provider-specific formats inside brokerdata.py or a dedicated provider
  module; pass normalized data to the rest of the app.
- Use injected transports in tests; never hit broker APIs from CI.
- Upstox uses OAuth, instrument_key values, optional SDK WebSocket streaming,
  and read-only profile/portfolio endpoints. Do not expose order placement by
  accident.

### Forecasting and model behavior

- Keep MODEL_VERSION synchronized with behavior changes.
- Preserve predict_symbol output: a predictions list containing horizon_days,
  predicted_price, change_pct, low, and high.
- Do not remove the sigma-based floor/ceiling. Conformal widths remain clamped
  to [0.25x, 4x] of the sigma halfwidth.
- Invalidate _pred_cache and stored predictions when model behavior changes.
- Never claim a forecast is guaranteed or expose a point prediction without its
  horizon, timestamp, data source, and uncertainty.

### Backtests and tracking

- Any execution-realism change needs an explicit flag or documented default and
  a hand-calculated replay test.
- Include commissions, slippage, spread, gaps, and corporate actions where the
  feature claims live-market realism.
- Reuse tracking._corp_adjusted_trades; never double-adjust already-adjusted bars.
- Keep in-sample optimization separate from out-of-sample evaluation.

### Frontend

- Edit templates and static files directly; there is no build step.
- Reuse CSS variables and existing components.
- Check narrow viewport behavior for UI changes.
- Keep server-rendered data escaped; do not inject raw payloads into HTML.

### Background jobs

Register handlers with:

~~~python
job_queue.register("kind", handler)

def handler(payload, progress):
    progress(done, total)
    return {"result": "..."}
~~~

Handlers must be idempotent, JSON-serializable, and safe with workers=0. Raise
on failure so the queue records the error.

## 8. Mandatory A/B gate for model work

Any change to model weights, intervals, regimes, features, calibration, training
windows, or model versions must include scripts/ab_<topic>.py.

The experiment must:

1. use identical origins, symbols, grids, and train/test splits for baseline and
   candidate;
2. report per-horizon RMSE, directional accuracy, and/or interval coverage;
3. keep tuning out of the test half;
4. record SHIP or REJECT in the module docstring, including rejected ideas;
5. change production constants only after a qualifying SHIP.

The default keep rule is a win on at least 3 of 4 horizons and at least 2 points
of aggregate improvement. If the experiment loses, commit the experiment and
verdict but do not change production behavior.

## 9. Review your own work before opening a PR

1. Inspect git diff --stat and git diff --check.
2. Confirm only issue-related files changed.
3. Search for secrets, debug prints, accidental network calls, and unbounded
   loops.
4. Check auth, user scoping, error codes, and response compatibility.
5. Check fresh and existing database behavior.
6. Read the targeted tests as a reviewer: do they prove acceptance criteria,
   failure paths, and no-network behavior?
7. Run targeted tests, fast gate, and smoke.
8. Update README, templates/learn.html, and docs/ when behavior or
   configuration changes.
9. Write a PR body with summary, issue link, risks, migration notes, and exact
   verification results.
10. Request review from @GOPAL715; do not merge it yourself.

## 10. Git, issue, and PR workflow

For normal issue work:

1. Claim the issue using the repository workflow/comment required by the issue.
2. Branch from the latest main with the issue branch name.
3. Keep one issue per branch and one focused commit series per PR.
4. Commit only source, tests, docs, and approved dependency changes.
5. Push the feature branch, open a draft PR by default, and include Closes #N.
6. Keep the issue updated when scope, risks, or test results change.
7. Wait for CI and review. The maintainer merges and tags.

Before any destructive Git operation—reset, checkout-overwrite, branch delete,
or history rewrite—stop and obtain explicit approval. Prefer a backup branch or
revert commit.

## 11. Definition of done

- [ ] Acceptance criteria are implemented and linked to tests.
- [ ] Targeted tests pass.
- [ ] Fast CI gate passes.
- [ ] scripts/smoke.py passes.
- [ ] Schema changes are additive and idempotent.
- [ ] User-owned data is scoped and secrets are protected.
- [ ] API docs and compatibility contracts are updated.
- [ ] Docs are updated for behavior/configuration changes.
- [ ] A/B verdict is recorded for model changes.
- [ ] PR contains issue link, summary, risks, and exact test results.
- [ ] Review is requested from @GOPAL715.

## 12. Common commands

~~~powershell
# status and focused inspection
git status --short --branch
git diff --check
rg -n "route|function|table_name" app.py db.py tests

# targeted tests
python -m unittest tests.test_brokerdata
python -m unittest tests.test_prediction
python -m unittest tests.test_backtest

# required verification
python scripts/smoke.py
python -m unittest discover -s tests

# model experiment example
python scripts/ab_weight_exponent.py
~~~

If a command is slow, split it into bounded chunks and report progress. Never
hide a failing test or replace a failing test with a weaker one without an
explicit, documented reason.
