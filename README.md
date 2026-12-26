# Stock Tracker

A local-first market dashboard for US and Indian stocks, plus crypto, forex,
futures, indices and ETFs. Built with **Python 3.12 + Flask + SQLite** and a
vanilla-JavaScript production frontend (no build step). An isolated React +
TypeScript + Vite workspace is also available under `frontend/` for the
incremental UI migration. The app runs fully offline in simulated mode, and in
`auto` mode it uses delayed Yahoo Finance data with a simulated fallback per
symbol.

## Highlights

- **Market data** - 3,100+ symbols; Yahoo Finance (delayed), official NSE/BSE
  bhavcopy EOD files, and optional BYOK broker quotes (Zerodha, Upstox, Dhan,
  Alpaca). `STOCK_MARKET_MODE=simulated|auto|real`.
- **Forecasting** - ensemble model (v7 conformal-blend intervals) with
  per-horizon 1/7/30/90-day forecasts, 80% ranges, confidence signals and
  sector/earnings context; every live forecast is logged and scored later.
- **Charting** - line/candles, SMA/EMA/RSI/MACD/Bollinger/VWAP/Stochastic/ATR,
  drawing tools, saved layouts, four-panel synced layouts, replay, magnet snap.
- **Backtesting** - SMA/RSI/MACD/Bollinger plus custom DSL strategies (scripts,
  named parameters), split-half and walk-forward optimizers, and OHLC realism:
  next-open fills, stop-loss/take-profit/trailing/limit entries, commissions,
  margin, borrow cost, gap-through fills and OCO brackets.
- **Portfolio** - holdings and paper trades, corporate-action-aware FIFO P&L,
  risk (VaR, correlation, beta, concentration), stress scenarios, dividend
  income, tax lots plus India/US realized-gains reports, planner and shareable
  read-only links.
- **Alerts** - price/trailing, formula, strategy, OI and metric alerts with an
  in-app notification center, outbound webhooks, Telegram and Web Push.
- **Research** - screener with saved presets and CSV export, weekly digest with
  snapshots, correlations, momentum leaderboards, compare, earnings calendar,
  index options, seasonality, market breadth, peer comparison and segment
  revenue.
- **Platform** - accounts with TOTP two-factor auth and optional external
  OIDC login/account linking, hashed API keys and per-key daily quotas,
  workspaces/roles, hash-chained audit log, sandbox or live Stripe billing with
  verified webhooks, durable background jobs, SSE live streaming plus optional
  reconnecting real-time feeds with stale detection, PWA offline support,
  Docker deployment, optional Postgres backend and Redis queue,
  i18n/multi-currency and a JSON metrics endpoint.

Account data exports include only the account ID and username in their `user`
field; internal session state and credentials are not exported.

## Stock project execution plan

This roadmap starts with a dependable Indian-market workflow for NIFTY, BANKNIFTY, and options. Follow the order below; each phase depends on earlier data, interface, and safety work. Detailed tasks and acceptance criteria live in the linked issues.

| Order | Issue | Phase outcome | Main owners |
|---:|---|---|---|
| 1 | [#188 - Confirm product scope and audit current features](https://github.com/GOPAL715/Stock-Market-Prediction/issues/188) | Agreed v1 users/markets, feature matrix, and five priority gaps | Sarath: finance/product; GOPAL715: engineering audit; both approve |
| 2 | [#189 - Make market data provenance and freshness trustworthy](https://github.com/GOPAL715/Stock-Market-Prediction/issues/189) | Source, timestamp, freshness, fallback, validation, and provider health | GOPAL715: implementation; Sarath: data validation |
| 3 | [#190 - Upgrade the chart workspace](https://github.com/GOPAL715/Stock-Market-Prediction/issues/190) | Reliable history/timeframes, interactions, drawings, indicators, layouts, replay, export | GOPAL715: implementation; Sarath: workflow review |
| 4 | [#191 - Connect Indian market context to charts](https://github.com/GOPAL715/Stock-Market-Prediction/issues/191) | Options, VIX, breadth, sectors, events, futures, and portfolio context | Sarath: interpretation; GOPAL715: integration |
| 5 | [#192 - Unify indicators, strategies, and backtesting](https://github.com/GOPAL715/Stock-Market-Prediction/issues/192) | Shared strategy logic across chart, screener, alerts, and realistic backtests | GOPAL715: implementation; Sarath: rules/examples |
| 6 | [#193 - Improve multi-condition alerts and watchlist scanning](https://github.com/GOPAL715/Stock-Market-Prediction/issues/193) | Explainable, freshness-aware alerts and reusable watchlist scans | GOPAL715: implementation; Sarath: product review |
| 7 | [#194 - Complete workspace isolation and production readiness](https://github.com/GOPAL715/Stock-Market-Prediction/issues/194) | Verified tenant boundaries, permissions, backup/restore, and operational readiness | GOPAL715: engineering/security; Sarath: data-boundary review |
| 8 | [#195 - Add safe chart and strategy sharing](https://github.com/GOPAL715/Stock-Market-Prediction/issues/195) | Revocable chart/script sharing and a moderated path to public community features | Both |

### Related NIFTY v1.0 implementation issues

These existing issues remain focused implementation work. Link the relevant one in a PR; don't duplicate its tasks in a new ticket.

- [#173 - Data reliability and Upstox intraday feed](https://github.com/GOPAL715/Stock-Market-Prediction/issues/173): supports Phase 2.
- [#174 - Financial logic and regime engine](https://github.com/GOPAL715/Stock-Market-Prediction/issues/174): supports market-context and strategy work in Phases 4-5.
- [#175 - Intraday prediction workflow and immutable snapshots](https://github.com/GOPAL715/Stock-Market-Prediction/issues/175) and [#176 - Live monitoring and outcome evaluation](https://github.com/GOPAL715/Stock-Market-Prediction/issues/176): support prediction and evaluation workflows in Phases 5-6.
- [#177 - NIFTY dashboard UI](https://github.com/GOPAL715/Stock-Market-Prediction/issues/177): coordinates with the chart/context work in Phases 3-4.
- [#178 - Historical validation (mandatory A/B gate)](https://github.com/GOPAL715/Stock-Market-Prediction/issues/178): applies to model/scoring changes in Phase 5.
- [#179 - 20-day live paper audit](https://github.com/GOPAL715/Stock-Market-Prediction/issues/179): complete the live audit before publishing public performance claims.

### How to execute the work

1. Start with the earliest open issue whose dependencies are merged. Read its acceptance criteria and inspect the relevant code and tests.
2. Claim the issue in GitHub and assign yourself. Sarath owns finance/product rules, reference examples, and market validation. GOPAL715 owns engineering implementation, tests, security, and deployment. Both review acceptance criteria.
3. Create a branch from the latest main using codex/<issue>-<short-description>, for example codex/189-data-freshness.
4. Keep each PR focused on one issue. If an issue is too large for one reviewable PR, split it into smaller issues before implementation.
5. Add/update tests for the acceptance criteria. Inject fetchers/transports; tests must not call live market or broker APIs.
6. Run the targeted tests, the fast CI gate, and python scripts/smoke.py. For JavaScript changes, verify the CI node --check step too.
7. Open a PR with Closes #N, exact verification results, migration/risk notes, and reviewer request. The maintainer merges it; do not push directly to main.
8. Don't start dependent work until its prerequisite PR is merged. Model changes require an origins-matched A/B experiment and recorded SHIP verdict before production behavior changes.
9. Never place broker orders from tests or development changes. Preserve user data; database changes must be additive and idempotent.

## Quick start

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows: .venv\Scripts\activate
# source .venv/bin/activate     # macOS/Linux
pip install -r requirements.txt
python app.py                  # http://127.0.0.1:5000
```

Fully offline:

```powershell
$env:STOCK_MARKET_MODE = "simulated"; python app.py
```

Browser smoke test (CI uses headless Chromium):

```powershell
pip install -r requirements-test.txt
python -m playwright install chromium
python -m unittest tests.test_playwright_smoke
```

The browser smoke suite also runs the offline PWA flow: a marked form is
queued while offline, replayed after reconnect, and a deliberately divergent
server snapshot is rejected and recorded as a conflict.

`docker compose up --build` is the one-command deployment (see below).

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `STOCK_SECRET_KEY` | dev value | Session signing + broker credential encryption. Required with `STOCK_HTTPS=1`; use a long random private value. |
| `STOCK_HTTPS` | `0` | Set to `1` behind an HTTPS reverse proxy; enables Secure session cookies and HSTS. |
| `STOCK_MARKET_MODE` | `simulated` (`auto` in Docker) | `simulated` / `auto` / `real` |
| `STOCK_DB_PATH` | `stock.db` | SQLite database file |
| `STOCK_DATABASE_URL` | unset | Optional Postgres URL (instead of SQLite) |
| `STOCK_WORKER_THREADS` | `2` when live | Background job workers |
| `STOCK_QUEUE_URL` | unset | Optional Redis URL for shared job queue + rate limits |
| `STOCK_REPLICA_URL` | unset | Optional read-replica database URL |
| `STOCK_BACKUP_DIR` | `backups` | Backup output directory |
| `UPSTOX_CLIENT_ID` / `UPSTOX_CLIENT_SECRET` / `UPSTOX_REDIRECT_URI` | unset | Upstox OAuth (server-side only) |
| `STOCK_OIDC_PROVIDERS` | unset | Comma-separated external OIDC login providers (e.g. `friends`); set `STOCK_OIDC_<NAME>_ISSUER`, `_CLIENT_ID`, `_CLIENT_SECRET`, optional `_REDIRECT_URI` / `_DISCOVERY_URL` / `_SCOPES` |
| `STOCK_OAUTH_AUTO_REGISTER` | `1` | Create a local account on first external OIDC login (`0` requires an existing linked account) |
| `STOCK_BASE_URL` | `http://127.0.0.1:5000` | Base URL used to build default OAuth redirect URIs |
| `STRIPE_SECRET_KEY` / `STRIPE_PRICE_PRO` / `STRIPE_WEBHOOK_SECRET` | unset | Live Stripe Checkout + Billing Portal and HMAC-verified, replay-guarded webhooks; unset keeps offline sandbox checkout |
| `STOCK_FEED_WS_URL` / `STOCK_FEED_SYMBOLS` / `STOCK_FEED_STALE_S` | unset / `30` | Optional WebSocket real-time feed with exponential-backoff reconnect and stale-feed status via `/api/feed/status` |

Checkout return URLs are set by the server; clients must not supply
`success_url` or `cancel_url` when creating a checkout session. Configure the
reverse proxy to reject untrusted Host headers because the server constructs
return URLs from the request host.

The public job endpoint accepts `ping` and `screener_digest` only. Digest
output is written to the server-configured `STOCK_DIGEST_DIR` (default
`backups`); clients cannot choose a filesystem directory. Backup, warehouse,
and delivery jobs remain available to trusted internal scheduling code.

More options (rate limits, CSRF, quotas, read replica, Redis queue, LLM
narratives, exports, logging) are documented in [AGENTS.md](AGENTS.md) and
`.env.example`. Copy `.env.example` to `.env` and replace the placeholders -
`.env` is git-ignored and must never be committed. `docker compose` loads
`.env` automatically; when running `python app.py` directly, set the same
variables in your shell (the Python process does not read `.env` itself).

Workspaces use a full data-boundary model with membership-based sharing. See
[docs/workspaces.md](docs/workspaces.md) for the selected model and additive
follow-up migrations. Until those migrations land, legacy user-owned records
remain isolated by `user_id`.

For multi-process workers, set `STOCK_QUEUE_URL=redis://...` and install the
optional `redis` package. The CI workflow validates the queue adapter against a
disposable Redis 7 service; SQLite and the in-memory queue remain the defaults.

Without Redis, each process counts requests independently. Workers that share
the same Redis queue URL and database share per-client, per-endpoint limits.
A burst returns HTTP 429 with a `Retry-After` delay in seconds. If Redis is
unreachable, this limiter allows requests until the connection recovers.

## Docker

The image is multi-stage, runs as the non-root `app` user with gunicorn, and
persists data in a named volume with a healthcheck on `/api/health`.

```bash
STOCK_SECRET_KEY=... docker compose up --build -d
docker compose down            # data stays in the stock-data volume
```

Cold boot on an empty volume creates and migrates the database automatically;
upgrades are additive and idempotent (`git pull && docker compose up --build -d`).
CI also performs a disposable cold boot, waits for the container healthcheck,
verifies `/api/health`, and removes the test volume afterward.
Back up first with `docker compose exec stock-tracker python scripts/backup.py
--db /data/stock.db --outdir /data/backups` (add `--encrypt` with the secret set).

### Production stack (Postgres + Redis)

For a shared multi-user installation, use the production Compose profile. It
starts the app with a Postgres 16 database, Redis 7 for the shared job queue
and rate limiter, and persistent volumes for all three. The production profile
defaults to secure cookies and HSTS; put an HTTPS reverse proxy in front of it
before using it. For isolated HTTP testing only, set `STOCK_HTTPS=0` explicitly.

```powershell
$env:STOCK_SECRET_KEY = "<long random string>"
$env:STOCK_DB_PASSWORD = "<strong database password>"
docker compose -f docker-compose.prod.yml up --build -d
```

`docker-compose.prod.yml` sets `STOCK_DATABASE_URL` to the Compose Postgres
service and `STOCK_QUEUE_URL` to Redis, waits for both healthchecks, and keeps
`/api/health` probing the app. The schema is created and migrated on first
connect. Stop with `docker compose -f docker-compose.prod.yml down` (named
volumes keep the data). The default `docker-compose.yml` remains the
single-node SQLite profile.

### Monitoring

`GET /metrics` returns JSON counters and timers, and `GET /metrics/prometheus`
exposes the same registry in Prometheus text exposition format for scraping.
Both are subject to the app's normal authentication settings. Structured JSON
logs go to stderr (`STOCK_LOG_LEVEL`) and slow queries can be logged by shape
with `STOCK_SLOW_QUERY_MS`; secrets are redacted from both.

The durable `encrypted_backup` job creates a Fernet-encrypted database and a
`.sha256` sidecar using `STOCK_SECRET_KEY`. Run a restore drill on a temporary
database before restoring production data:

```powershell
python scripts/backup.py --db /data/stock.db --outdir /data/backups --encrypt
python scripts/backup.py --db /tmp/restore.db --restore /data/backups/<file>.db.enc --encrypt
python -c "import sqlite3; print(sqlite3.connect('/tmp/restore.db').execute('PRAGMA integrity_check').fetchone())"
```

### HTTPS reverse proxy

Terminate TLS at a reverse proxy such as Nginx or Caddy and proxy the request
to the container's HTTP listener on port 5000. Set `STOCK_HTTPS=1` in the
Compose environment only after the proxy is serving HTTPS:

```powershell
$env:STOCK_SECRET_KEY = "replace-with-a-long-random-value"
$env:STOCK_HTTPS = "1"
docker compose up --build -d
```

The proxy should forward `Host` and `X-Forwarded-Proto: https` and redirect
plain HTTP to HTTPS. With `STOCK_HTTPS=1`, the app marks its session cookie
`Secure` and sends `Strict-Transport-Security: max-age=31536000;
includeSubDomains`. Keep the setting at `0` for local HTTP development; HSTS
must not be enabled on a hostname that is still expected to serve HTTP.
When `STOCK_HTTPS=1`, startup rejects a missing, blank, or development-default
`STOCK_SECRET_KEY`. Plain HTTP mode is for development and does not enforce
this check.

All pages send a strict `Content-Security-Policy` (`default-src 'self'`,
`script-src 'self'`, `style-src 'self'`, `object-src 'none'`, `frame-ancestors
'none'`) with no `unsafe-inline` or `unsafe-eval`. Frontend scripts therefore
live in `static/js/` and templates avoid inline script/style attributes; the
Playwright smoke suite fails on any CSP violation.

## Broker data (BYOK, read-only)

Connect brokers in **Settings** with your own credentials; tokens are
encrypted at rest and masked in every response. No broker orders are ever
placed.

Upstox additionally supports OAuth, historical/intraday candles, portfolio
reads, option chains and an optional SDK WebSocket stream. Register an app in
[Upstox Developer Apps](https://upstox.com/developer/apps), set the environment
variables above, then use **Settings -> Upstox -> Connect**. Tokens expire at the
next 03:30 IST; reconnect rather than assuming a refresh token. Disconnecting
removes the local token and stops the stream (it does not revoke it on Upstox).

| Feature | Use |
|---|---|
| Quote with depth/OHLC/OI | Stock page broker quote or `GET /api/broker-quote?provider=upstox&symbol=NIFTY` |
| Historical / intraday candles | `GET /api/brokers/upstox/candles?symbol=NIFTY&interval=day&from=...&to=...` (`intraday=1` for today) |
| Index option chain (prices, OI, IV, PCR, max pain) | Index options -> choose Upstox, or `GET /api/indices/NIFTY/options/chain?provider=upstox` |
| Profile, holdings, positions, orders | `GET /api/brokers/upstox/{profile,holdings,positions,orders}` |
| Live market feed | `POST /api/brokers/upstox/stream` with `{"symbols":["NIFTY"]}`, then `/api/stream` (DELETE to stop) |

Yahoo/bhavcopy remain the default model inputs; using broker data in forecasts
requires an origins-matched A/B experiment under [AGENTS.md](AGENTS.md).

## Data and model notes

Real history is cached in SQLite (`price_history`), refreshed in the
background, and merged with bhavcopy EOD bars. Model changes only ship with a
recorded A/B verdict from `scripts/ab_*.py`. Forecasts include their horizon,
timestamp, data source and uncertainty, and are not guarantees. The
`GET /api/health` endpoint reports real/simulated/cached symbol counts and a
`readiness` object. Readiness checks the database connection and migration
marker, writable database directory, and free disk space. Set
`STOCK_MIN_FREE_BYTES` to change the 10 MiB disk threshold. Job workers drain
accepted jobs when the process shuts down, then stop their threads.

Every A/B script imports the shared `scripts/ab_common.py` evaluation contract:
random-walk and momentum baselines, per-horizon calibration curves and Brier
scores, plus fee/slippage-adjusted returns. The keep rule remains a win on at
least 3 of 4 horizons with at least 2 points of aggregate improvement; each
experiment records its SHIP or REJECT verdict in its module docstring.

## Testing and quality gates

```powershell
# targeted suite
python -m unittest tests.test_backtest
# fast CI gate (32 suites, see .github/workflows/tests.yml)
python -m unittest tests.test_a11y tests.test_alerts tests.test_api_docs `
  tests.test_api_keys tests.test_audit tests.test_auth tests.test_backtest `
  tests.test_billing tests.test_brokerdata tests.test_compare tests.test_docker_config `
  tests.test_feed tests.test_formula_alerts tests.test_import_export tests.test_jobs `
  tests.test_market_status tests.test_mfa tests.test_notification_prefs `
  tests.test_notifications tests.test_observability tests.test_oidc `
  tests.test_paper_trades tests.test_planner tests.test_prediction tests.test_realdata `
  tests.test_route_split tests.test_settings tests.test_strategy_alerts tests.test_stream `
  tests.test_webhooks tests.test_webpush tests.test_workspace_data_model
# end-to-end offline proof
python scripts/smoke.py
```

CI also runs `ruff check .` (`.ruff.toml`), `mypy` (`mypy.ini`: typed foundation
modules require full annotations; legacy modules are grandfathered for
incremental migration), `node --check` on every `static/js/*.js`, and the fast
suite under `coverage` with a minimum threshold.
The `postgres-parity` CI job starts a disposable Postgres 16 service, installs
the optional `psycopg` driver, and runs `tests.test_db_backend` with
`STOCK_TEST_DATABASE_URL`; SQLite remains the default local backend.
The full suite is `python -m unittest discover -s tests` (slow suites are listed
in AGENTS.md). Tests never hit the network - fetchers and transports are
injected.

## API

Every JSON route is available under both `/api/...` and the versioned
`/api/v1/...` alias. The full, always-current inventory is at
`GET /api/docs.json` and the rendered docs at `/api-docs`. Authentication is a
session cookie or an `X-API-Key` header (keys are created on the Account page;
each key has a daily quota with `429` + `Retry-After` when exhausted).

Optional TOTP two-factor authentication is managed on the Account page or via
`/api/account/mfa/setup`, `/enable` and `/disable`: the secret is stored
encrypted with `STOCK_SECRET_KEY`, login requires a 6-digit authenticator code
once enabled, and accepted codes cannot be replayed.

Starters:

| Endpoint | Description |
|---|---|
| `GET /api/health` | Liveness, mode and symbol counts |
| `GET /api/stocks?q=&sort=&order=&market=` | All quotes (`market=ALL|US|IN`) |
| `GET /api/stocks/<symbol>/prediction?horizon=30` | Full forecast payload |
| `GET /api/stocks/<symbol>/history?range=1M` | Price series |
| `GET /api/screener?...&format=csv` | Filtered stocks / CSV |
| `GET /api/stream` | SSE live ticks and notifications |

```bash
curl -X POST localhost:5000/api/paper-trades -H "Content-Type: application/json" \
     -d '{"symbol":"AAPL","side":"buy","qty":5,"price":195}'
curl localhost:5000/api/paper-trades
```

## Project layout

```
app.py            App factory, wiring and remaining routes
market.py         Symbol universe, simulated engine, market hours
realdata.py       Yahoo fetch + SQLite price cache + bhavcopy import
prediction.py     Ensemble model, intervals, walk-forward backtest
backtest.py       Close/OHLC simulators, DSL, optimizers, strategy JSON
tracking.py       Accuracy, paper portfolio, analytics, broker imports
fundamentals.py   Fundamentals/options/financials caches and analytics
brokerdata.py     BYOK providers, encryption, masking, Upstox client
alerts.py         Alert condition evaluation
planner.py        SIP / goal planner math
auth.py           Password hashing, API keys, VAPID keypairs
mfa.py            TOTP two-factor authentication (RFC 6238, stdlib only)
db.py             SQLite schema, migrations and Store methods
jobs.py           Durable background job queue
security.py       Rate limiting and CSRF helpers
observability.py  Structured logs, metrics, redaction
scale.py          External queue adapter + read-replica router
perf.py           Bounded TTL cache and payload trimming
tax.py            FIFO capital-gains reports (India / US)
workspaces.py     Workspace role matrix
i18n.py           Translation catalogue and FX helpers
seasonality.py    Permutation-tested calendar effects
narratives.py     Grounded narrative generation (local LLM opt-in)
billing.py        Plans, Stripe live/sandbox checkout, portal, verified webhooks
oidc.py           External OIDC discovery, PKCE, JWKS/ID-token verification
feed.py           Real-time feed reconnect/backoff and stale detection
web/              Blueprints: docs, account, brokers, portfolio, backtests,
                  billing, oauth, feed, runtime_handlers
templates/        Server-rendered pages (27)
static/js, css/   Existing Flask UI modules and styles (no bundler)
frontend/         React + TypeScript + Vite migration workspace
tests/            73 unittest modules
scripts/          smoke.py, backup.py, A/B experiments, benchmarks
Dockerfile / docker-compose.yml
```

The React workspace runs separately from Flask during development and proxies
`/api/*` to the existing backend. See [frontend/README.md](frontend/README.md)
and [docs/FRONTEND-ARCHITECTURE.md](docs/FRONTEND-ARCHITECTURE.md) for the
current boundaries and migration order. The React dashboard is an incremental
surface; Flask routes, templates, and production serving remain authoritative
until feature migration is complete.

## Contributing

Read [AGENTS.md](AGENTS.md) first, then [CONTRIBUTING.md](CONTRIBUTING.md).
Work is tracked in GitHub issues (tracker #38) and the improvement plan in
[docs/ROADMAP-IMPROVEMENTS.md](docs/ROADMAP-IMPROVEMENTS.md). One issue, one
focused PR; the maintainer merges and tags.

> **Disclaimer:** market data may be delayed and the forecasting/backtesting
> output is for education and research - not investment advice. Simulated
> fallback prices are not real market data.

