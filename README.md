# 📈 Stock Tracker

A stock market dashboard built with **Python + Flask**. By default (`auto`
mode) it loads **real daily prices for US and Indian (NSE) stocks from Yahoo
Finance** via `yfinance` (delayed data, no API key needed), automatically
falling back to simulated prices per symbol if a fetch fails. Set
`STOCK_MARKET_MODE=simulated` for fully offline simulated data, or
`STOCK_MARKET_MODE=real` to require live data.

## Roadmap & contributing

Work is planned in [ROADMAP.md](ROADMAP.md) (Tier 2–6, 37 numbered issues, one
per deliverable) and the workflow is in [CONTRIBUTING.md](CONTRIBUTING.md).
Claim an issue by commenting "I am working on this"; the `claim` workflow
assigns you. Every model change requires an A/B experiment with a recorded
verdict before it ships. Coding agents must read [AGENTS.md](AGENTS.md) first.

### Upstox live integration

Upstox is a separate, read-only, bring-your-own-token provider; no broker
orders are placed. For browser OAuth, register an app in [Upstox Developer
Apps](https://upstox.com/developer/apps) and set these server environment
variables (never commit credentials):

- `STOCK_SECRET_KEY`: a stable, strong secret used for session signing and
  broker credential encryption.
- `UPSTOX_CLIENT_ID` and `UPSTOX_CLIENT_SECRET`: the registered Upstox app.
- `UPSTOX_REDIRECT_URI`: the exact registered callback, e.g.
  `http://127.0.0.1:5000/api/brokers/upstox/callback` for local development.
  In production use the registered HTTPS URL. If unset, the server uses its
  external callback URL. Docker Compose passes these variables through.

Open **Settings → Upstox → Connect / reconnect Upstox** and complete the
broker's official login. Alternatively save a manually generated access token
in the broker form. Test the saved token using **Test connection** (e.g.
RELIANCE). Regular OAuth tokens expire at the next 03:30 IST; reconnect rather
than assuming a refresh token exists. Disconnect removes the local encrypted
token and stops the stream (it does not revoke the token on Upstox's server).

| Feature | Use |
|---|---|
| Quote including depth, OHLC, timestamp and OI | Stock page broker quote or `GET /api/broker-quote?provider=upstox&symbol=NIFTY` |
| Historical candles | `GET /api/brokers/upstox/candles?symbol=NIFTY&interval=day&from=2025-01-01&to=2025-12-31` |
| Today's intraday candles | `GET /api/brokers/upstox/candles?symbol=NIFTY&interval=5minute&intraday=1` |
| Index options, CE/PE, OI/change, IV, PCR, max pain | Index options → choose Upstox (NIFTY, BANKNIFTY, FINNIFTY, SENSEX); `GET /api/indices/NIFTY/options/chain?provider=upstox` |
| Profile, holdings, positions, order history | `GET /api/brokers/upstox/{profile,holdings,positions,orders}` |
| Market feed | `POST /api/brokers/upstox/stream` with `{"symbols":["NIFTY","RELIANCE"]}`, then GET status or listen to `/api/stream`; DELETE to stop |

Equities are resolved by an exact match from the official instrument search API;
explicit instrument keys work for candles and streams. Historical candle
intervals accept 1–300 minutes, 1–5 hours, day/week/month, subject to Upstox
history and request limits. A stream uses the optional SDK and is
process-local: run one app worker for streaming, restart if interrupted.
Broker payloads are not cached by the browser's offline worker or the shared
Yahoo option-chain cache. Missing access, unavailable expiries and provider
errors are surfaced instead of silently substituting other data.

Yahoo/bhavcopy remain the default model inputs. Upstox is a separate source
for live observation and comparison: integrating it into forecasts requires
an origins-matched A/B accuracy experiment under AGENTS.md. Live validation
requires the user's actual Upstox account and a market session.

API references: [instrument search](https://upstox.com/developer/api-documentation/instrument-search/),
[full quotes](https://upstox.com/developer/api-documentation/get-full-market-quote/),
[V3 history](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/),
[V3 intraday](https://upstox.com/developer/api-documentation/v3/get-intra-day-candle-data/),
[option chain](https://upstox.com/developer/api-documentation/get-pc-option-chain/).

## Release v1.56

Shareable strategy JSON: the stock-page backtest toolbar can export a custom
strategy (DSL, params, config) as a versioned `strategy-v1` document and import
one back into the form; unknown schema versions are rejected.

OHLC backtest realism: margin requirement per position (with entries blocked
when free margin is insufficient), annual borrow cost on short positions, and
gap-through stop/take-profit fills, all exposed in the backtest toolbar.

## Release v1.55

v1.55 adds parameterised custom strategies: shorthand indicators with defaults
(`sma(n)`, `ema(n)`, `rsi(n)`, `atr(n)`), named parameters threaded through
expressions (`sma(close, fast) > sma(close, slow)`), and
`POST /api/backtest/<symbol>/sweep` — a split-half walk-forward sweep ranked
strictly out-of-sample with train metrics shown for contrast only; malformed
or unknown parameters return 400.

Complete stock platform: real US/India market data (Yahoo Finance, cached
with simulated fallback), calibrated ensemble forecasts (v6: per-horizon
weights + magnitude shrinkage, measured 54.7% directional accuracy /
6.41% MAPE on 360 walk-forward forecasts), portfolio analytics, alerts
(price/trailing/metric/signal-flip/target-crossing/shift) with an in-app
notification center, webhooks and Web Push, SSE live streaming, screener
with saved presets, weekly digest snapshots with week-over-week
comparisons, CSV reports, JSON export/import, scheduled backups with
restore, multi-user auth with API keys and audit log, API docs, PWA
offline support, and a Docker deployment (`docker compose up`).
Since v1.2: options chains with Black–Scholes greeks (Δ/γ/θ/vega) and
ATM implied-volatility history + percentile (vs realized vol), four
backtest strategies (SMA crossover, RSI mean-reversion, MACD, Bollinger
breakout — all savable), multi-timeframe trend alignment, per-event
earnings reaction history with drift stats, trending-news ranking,
broker CSV import, metric alerts on RSI / MTF score / news sentiment /
IV percentile, and screener IV + earnings-reaction fields. Later
additions: scheduled/bulk options refresh with IV snapshots, IV term
structure/skew/max-pain, per-symbol model accuracy and interval
calibration, historical EPS surprises vs reactions, sentiment-swing
and IV-jump digest notifications, and backtest slippage + win/loss
trade statistics.
Verified by automated tests and `scripts/smoke.py`. v1.54 adds a durable
background job queue (`POST /api/jobs`, status polling; screener warming
runs on it, 2 workers when live, `STOCK_WORKER_THREADS` to tune).
v1.53 upgrades forecast
intervals to a conformal blend (model v7): per-symbol conformal quantiles
from walk-forward residuals blended (geometric mean, clamped) with the
sigma band — A/B winner on 1,050 origins/horizon (coverage errors
0.6/1.3/3.1/7.8 vs 5.8/6.9/0.4/11.2 before). v1.52 adds official
exchange EOD data: NSE/BSE bhavcopy files import into the price cache
(manual `POST /api/data/bhavcopy` plus a daily background import),
independent of Yahoo. v1.51 adds BYOK broker
data: plug your own Zerodha/Upstox/Dhan/Alpaca credentials into Settings
(encrypted at rest, masked in every response) and the stock page shows a
live quote through your own broker entitlement — no exchange licence needed
on our side. v1.50 clears the
remaining backlog: fixed layout-draw undo (now removes the last saved
drawing), strategy/OI alerts evaluated hourly by the background scheduler
(not just on page reads), OHLC-precision fills for portfolio and intraday
custom backtests, `vwap()` with real volume, MCX futures symbols, an
install-app PWA button, Excel (.xlsx) broker imports, and a screener
forecast-warming job with progress. Two further A/Bs (shrinkage re-tune,
interval confirmation at n≈3,900/492) both rejected changes — current
factors/scales stand. v1.49 completes the
remaining polish: draw directly inside layout panels (shared per-symbol
storage with the stock page, magnet included), server-saved named layouts,
OI-change alerts (notify when a strike's open interest jumps between chain
fetches), `vwap()` in the strategy DSL with real volume plumbing, adjusted
intraday bars, and a second A/B showing ensemble weighting exponent makes
no measurable difference at n=3,864 origins (p=2 kept — weights were
already per-symbol since v6). v1.48 completes the
A→E program: paper-trade P&L is now corporate-action aware (pre-split lots
restated to post-split shares; dividend cash accrues for shares held before
each ex-date, shorts owe it), the screener gains a sub-second quotes-only
fast mode (`?fast=1`), and a split-half A/B experiment tested per-horizon
interval recalibration against the current 0.9 scale (verdict in
`scripts/ab_interval_recalibration.py`; no model change shipped unless it
won on identical origins). v1.47 is scripting and
options intelligence: DSL v2 adds `stoch/macd/atr` series functions and
multi-statement scripts (`fast = sma(...)` … `entry:`/`exit:` lines),
strategy alerts notify on each new buy/sell trade a custom strategy
produces, options chains record open-interest snapshots with a
between-fetches change diff endpoint, and the strategy builder plots
BS-repriced payoff curves (now / mid-life / expiry). v1.46 adds universe and
fundamentals depth: 28 ETFs (SPY/QQQ/GLD/INDA…), 14 more crypto pairs and
6 more forex pairs (NZDUSD, EURJPY, USDSEK…), quarterly statements with an
annual ROE/Debt-to-Equity trend chart, and insider-transaction +
institutional-holder panels per stock. v1.45 is charting
parity: layout panels now sync crosshair + OHLC legend by date (hover once,
all charts follow), replay scrubs every panel together, drawings created on
a stock page render read-only in layouts, and a Magnet toggle snaps drawing
points to the nearest OHLC value of the bar. v1.44 is precision
round 2: Yahoo daily bars are now split/dividend-adjusted (Adj Close
scaling) so backtests and indicators stay correct across corporate
actions; OHLC-mode backtests gain next-bar limit entries and per-share
commissions; and a walk-forward optimizer (expanding windows, adaptive
re-picking + fixed-parameter out-of-sample rankings) joins the split-half
optimizer. v1.43 adds the
precision/universe sprint: crypto, forex, futures and index symbols
(BTCUSD, EURUSD, ES1/GC1/CL1…, NIFTY/SPX/VIX) alongside stocks, an
OHLC-precision backtest mode (next-open fills, intrabar stop-loss /
take-profit / trailing-stop with gap-through handling), new strategy-DSL
functions (`roc`, `stdev`, `delay`), full dividend + split history per
stock, and a TradingView-style 4-panel synced chart layout page. v1.42 adds the
TradingView-parity completions: chart drawing tools (trend lines,
horizontal lines, Fibonacci, boxes, measure, text — persisted per symbol,
with one-click price alerts at the last drawn line), short-selling and
pyramiding in custom/portfolio backtests, index options chains (NIFTY,
BANKNIFTY, FINNIFTY, SENSEX, S&P 500, Nasdaq — best-effort via Yahoo) with
a dedicated page, and screener CSV export (`?format=csv`). v1.41 adds the
TradingView-breakout sprints: 3,100+ symbol universe with lazy engine
histories, screener DSL, custom strategy DSL, Monte-Carlo trade stats,
equal-weight rebalance backtests, analyst revision momentum, IV surface,
formula alerts, FIFO paper P&L, RRG sector rotation, backtest/chart
sharing, and the in-app Learn section. v1.40 completes
the TradingView-breakout program: 300-symbol universe (200 IN / 100 US),
extended fundamentals (ROE/debt/growth/margins) + NSE industry supplement,
charting parity (EMA/Bollinger/VWAP/log/Stochastic/ATR/replay/custom
formulas), options strategy builder, paper-trading journal with alert/
backtest following, calibration chart + shareable backtest links, and
intraday backtests.

## Features

- **Market page** — 40 stocks (21 US, 19 India/NSE) with live-ticking prices,
  day change, sparklines, search, US/India market filter, sorting, and a
  persistent ★ watchlist.
- **Predictions page** — forecast table for every stock (filter by market and
  1/7/30/90-day horizon) with signal, confidence, and backtest accuracy.
- **Stock page** — interactive chart (1D / 1W / 1M / 6M / 1Y / 5Y) with line or
  candlestick mode, SMA-50/200 overlays, RSI/MACD subplots, volume bars, a
  dashed forecast extension + Monte Carlo fan, day stats, a prediction panel
  (per-horizon prices, 80% ranges, RSI/SMA/volatility-regime/trend-strength/
  52-week-range/beta indicators, earnings countdown + expected move,
  sector-relative signal), fundamentals/analyst/news panels, a buy form,
  an options-chain panel (near-ATM calls/puts with Δ/γ/θ/vega tooltips,
  expiry selector), per-event earnings reaction history (reaction % +
  5-day drift with averages), and multi-timeframe (daily/weekly/monthly)
  trend alignment in the prediction panel.
- **Portfolio** — holdings with quantity, weighted-average buy price, live
  value, P&L, and allocation weight. Persisted in SQLite (`stock.db`).
- **Screener** — filter all stocks by market (US/India), forecast signal,
  confidence, trend, RSI range, predicted-change range, fundamentals
  (market cap / P/E / dividend yield / analyst upside in listing currency),
  earnings/ex-dividend windows, and news sentiment for any horizon, with
  sorting by any of those fields plus saved presets. Rows also carry ATM
  implied vol + IV percentile and average earnings-day |move| %, both
  sortable (unknowns last).
- **Earnings calendar** — upcoming results dates across the universe with
  EPS estimates, refreshed on demand and scheduled in the background.
- **Fundamentals** — market cap, P/E and dividend yield from Yahoo Finance,
  cached in SQLite; shown on stock pages with a manual refresh button.
- **Accounts** — register/login required; watchlist, portfolio, alerts and
  live prediction logs are per-user (first account claims pre-auth data).
- **Weekly digest** — printable page combining watchlist (with MTF alignment
  and news sentiment per card), portfolio forecast and model accuracy;
  snapshots auto-save weekly and week-over-week deltas (including MTF
  alignment changes, which also fire notifications) are shown on the
  Digest page, alongside upcoming earnings and ex-dividend calendars.
  Watchlist digest rows/cards also carry ATM IV + percentile and average
  earnings-day |move|.
- **Backtest simulator** — four strategies on the stock page (SMA crossover,
  RSI mean-reversion, MACD momentum, Bollinger breakout), all with
  next-close execution, fee + optional slippage (% applied at fills), and
  buy-and-hold comparison; runs are savable per-user, split-half parameter
  optimizers exist for every strategy, and the same strategies/optimizers
  run at portfolio level on reconstructed value series.
- **Options** — nearest-expiry ATM straddle implied move, ATM IV estimated
  from the straddle, IV-vs-realized-vol comparison, IV snapshot history
  with percentile (recorded on every options refresh), IV term structure
  across expiries, near-ATM chains with per-contract IV and
  Black–Scholes greeks (Δ/γ/θ/vega), an IV-skew chart, and an IV-history
  chart against realized vol.
- **Reports** — one-click CSV downloads (portfolio, forecasts, alerts,
  accuracy) from the respective pages; endpoints under `/api/reports/`.
- **Forecast accuracy** — every live prediction is logged; historical
  walk-forward predictions are backfilled from price history and scored
  against actual closes once their horizon matures (directional accuracy,
  MAPE, RMSE overall / by horizon / by market / by symbol).
- **Price alerts** — above/below and **trailing-stop** (% from peak) target
  alerts for any US/Indian stock, evaluated on every live tick/refresh (and
  on read); an alert fires once, then can be reactivated (peak resets).
  Reusable per-user **alert templates**, signal-flip alerts, analyst-target
  crossing alerts, and ≥5pt prediction-shift alerts ride the same pipeline.
  Metric-crossing alerts cover P/E, analyst upside, RSI(14), multi-timeframe
  score, news sentiment, and IV percentile.
  Quick-alert form on each stock page; nav badge shows watching alerts.
- **Portfolio analytics** — sector-allocation donut (per currency + combined
  USD via cached USDINR), equal-weight drift with suggested trades, risk
  metrics (volatility/drawdown/beta + reconstructed equity curve),
  diversification benefit (avg pairwise correlation), health score (HHI),
  estimated dividend income + upcoming ex-dates, tax-lot buckets, and an
  SMA backtest + split-half optimizer over the whole portfolio.
- **Compare & leaderboards** — normalized multi-symbol comparison chart,
  momentum leaderboards (1/7/30/90d), most-correlated-peer suggestions,
  correlation-matrix heatmap, market-breadth cards, and a global-indices
  strip (NIFTY/SENSEX/S&P 500/NASDAQ/USDINR).
- **Backups** — scheduled daily SQLite backups (30-day retention), automatic
  safety snapshot before every import, and list/download/restore from the
  Account page or `scripts/backup.py` CLI.
- **JSON API** — everything the UI uses is also available over HTTP (below).

## Run

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
python app.py                 # open http://127.0.0.1:5000  (auto mode: real Yahoo data)
$env:STOCK_MARKET_MODE="simulated"; python app.py   # fully offline simulation
```

Real history is cached on disk in `stock.db` (`price_history` table): after
the first download, startup applies the cache instantly when it's under
12 hours old, and the background refresh then fetches only the last 10 days
every minute and merges them in. The Predictions page, stock charts (with
real trading dates), portfolio forecast, and all indicators run on the real
history. `GET /api/health` reports how many symbols are real vs simulated
and how many are cached.

## Accounts & deployment

Accounts are **required by default**: register at `/register` (the first
account claims any pre-auth data in `stock.db`), then log in at `/login`.
Watchlists, portfolios, alerts and live prediction logs are per-user;
price history/forecasts/backfill are shared. Passwords use PBKDF2-HMAC.

| Env var | Purpose |
|---|---|
| `STOCK_SECRET_KEY` | Session signing key — **set a long random value in production** |
| `STOCK_MARKET_MODE` | `simulated` \| `auto` \| `real` (script default: `auto`) |

Security headers (CSP `default-src 'self'`, `nosniff`, `DENY` framing,
same-origin referrer) are sent on every response.

Production (Linux/gunicorn, one worker because the live engine is
in-process; the DB is SQLite — put it on a persistent volume):

```bash
pip install -r requirements.txt -r requirements-prod.txt
STOCK_SECRET_KEY=... STOCK_MARKET_MODE=auto \
  gunicorn --bind 0.0.0.0:5000 --workers 1 --threads 4 app:app
# or:  docker build -t stock-market . && docker run -p 5000:5000 -e STOCK_SECRET_KEY=... stock-market
```

### Docker deployment

The image is multi-stage and runs as the non-root `app` user with gunicorn
(never the Flask dev server). `docker compose up --build` starts it with a
named volume for `/data` and a healthcheck on `/api/health`.

Required/optional environment variables:

| Env var | Required | Purpose |
|---|---|---|
| `STOCK_SECRET_KEY` | yes | Session signing + BYOK encryption root |
| `STOCK_MARKET_MODE` | no (`auto`) | `simulated` \| `auto` \| `real` |
| `STOCK_DB_PATH` | no (`/data/stock.db`) | SQLite file; keep it on the volume |
| `STOCK_WORKER_THREADS` | no (`2`) | Background job workers |
| `STOCK_BACKUP_DIR` | no (`/data/backups`) | Backup output directory |

Cold boot from an empty volume: `docker compose up --build` creates
`/data/stock.db` on first start and the schema migrates itself. Data persists
across `docker compose down` / `up` because it lives in the `stock-data`
volume.

Upgrading: `git pull && docker compose up --build -d`. Migrations are additive
and idempotent, so an existing volume keeps its data. Back up first with
`docker compose exec stock-tracker python scripts/backup.py --db /data/stock.db --outdir /data/backups`
(encrypted: add `--encrypt` with `STOCK_SECRET_KEY` set).

## Test

```bash
python -m unittest discover -s tests -v
```

The PR workflow also runs Ruff (`E`, `F`, `I`, `UP`, and `B` checks),
`node --check` across every `static/js/*.js` file, and a fast-suite coverage
report with a 30% minimum. The Ruff policy is defined in `.ruff.toml` so local
and CI checks use the same rules.

## API

| Endpoint | Description |
|---|---|
| `GET /api/health` | Liveness + symbol count |
| `GET /api/stocks?q=&sort=&order=&market=` | All quotes (`sort`: `change_pct`, `price`, `name`, `volume`; `market`: `ALL`/`US`/`IN`) |
| `GET /api/predictions?market=&horizon=` | Forecasts for all stocks (`horizon`: 1/7/30/90) |
| `GET /api/screener?...` | Filtered stocks (`market`, `signal`, `confidence`, `trend`, `min/max_rsi`, `min/max_change_pct`, `min/max_market_cap`, `min/max_pe`, `sort`, `order`); add `format=csv` for a CSV download |
| `GET /api/stocks/<symbol>/fundamentals`, `POST .../refresh`, `POST /api/fundamentals/refresh?market=` | Cached fundamentals (market cap/P/E/yield) + refresh from Yahoo |
| `GET /api/stocks/<symbol>/prediction?horizon=30` | Full forecast: horizons, 80% range, signal, backtest, indicators |
| `GET /api/stocks/<symbol>` | Single quote |
| `GET /api/stocks/<symbol>/history?range=1M` | Series (`1D` `1W` `1M` `6M` `1Y` `5Y`) |
| `GET / POST /api/watchlist`, `DELETE /api/watchlist/<symbol>` | Watchlist |
| `GET / POST /api/portfolio`, `DELETE /api/portfolio/<symbol>` | Holdings & P&L |
| `GET /api/portfolio/forecast?horizon=30` | Forecast value per holding + per-currency totals (USD/INR never mixed) |
| `GET / POST /api/alerts`, `PATCH`/`DELETE /api/alerts/<id>` | Price alerts (`above`/`below`, fires once, `PATCH {active}` to reactivate) |
| `GET /api/prediction-accuracy?market=&source=&horizon=` | Score logged forecasts vs actuals (lazy-seeds backfill on first use) |
| `POST /api/prediction-accuracy/backfill?symbol=` | Backfill walk-forward forecasts from history (idempotent; `?force=true` re-scores with the current model) |
| `GET /api/stocks/<symbol>/backtest?strategy=sma\|rsi\|macd\|bollinger\|custom&fee=&slippage=` | Strategy backtest (next-close execution; custom adds `entry/exit/short/pyramid` and `exec=open` OHLC mode with `sl/tp/trail` %, `limit` entry %, `cps` per-share commission); `.../optimize?strategy=` split-half grid search |
| `GET /api/stocks/<symbol>/corporate-actions`, `POST .../refresh` | Full dividend + split history (cached) |
| `GET /api/stocks/<symbol>/backtest/walkforward?strategy=&windows=` | Expanding-window walk-forward (adaptive + fixed-param rankings) |
| `GET /api/stocks/<symbol>/quarterly`, `POST .../refresh` | Quarterly statements history (cached) |
| `GET /api/stocks/<symbol>/insider`, `GET .../holders` (+ refresh) | Insider transactions / top institutional holders (cached, best-effort) |
| `GET/POST /api/strategy-alerts`, `DELETE /api/strategy-alerts/<id>` | Notify on new buy/sell trades from a custom-DSL strategy |
| `GET /api/stocks/<symbol>/options/oi-changes?expiry=` | OI changes between the last two chain fetches |
| `GET/POST /api/oi-alerts`, `DELETE /api/oi-alerts/<id>` | Notify when a strike's OI moves ≥ threshold % between fetches |
| `GET/POST /api/layouts`, `DELETE /api/layouts/<id>` | Per-user saved chart layouts |
| `GET /api/stocks/<symbol>/options`, `POST .../options/refresh`, `POST /api/options/refresh-all?market=` | ATM straddle implied move/IV (+term structure) and refresh (records IV snapshots) |
| `GET /api/stocks/<symbol>/options/chain?expiry=`, `POST .../chain/refresh` | Near-ATM chain with per-contract IV + BS greeks + max pain |
| `GET /api/indices/<name>/options/chain?expiry=`, `POST .../chain/refresh` | Index options chain (NIFTY/BANKNIFTY/FINNIFTY/SENSEX/SPX/NDX, best-effort) |
| `GET /api/stocks/<symbol>/options/iv-history` | ATM IV snapshot history + percentile stats |
| `GET /api/stocks/<symbol>/earnings-events`, `.../earnings-surprises` | Per-event earnings reactions/drift; historical EPS surprises |
| `GET /api/model-accuracy?market=`, `GET /api/stocks/<symbol>/model-accuracy` | Per-model walk-forward accuracy (market or one symbol) |
| `GET /api/interval-calibration?market=`, `GET /api/stocks/<symbol>/interval-calibration` | 80% interval coverage (market or one symbol) |
| `GET /api/trending-news?days=` | Symbols ranked by recent headline mentions |
| `GET /api/stream` | SSE live ticks + notification events (polling fallback in UI) |
| `POST /api/portfolio/import-csv` | Import holdings from a broker CSV (pre-import backup) |
| `GET/POST/DELETE /api/push/...` | Web Push VAPID key + subscription management |
| `GET /api/reports/portfolio.csv` | Holdings report (per-user) |
| `GET /api/reports/predictions.csv?market=&horizon=` | Forecasts report |
| `GET /api/reports/alerts.csv` | Alerts report (per-user) |
| `GET /api/reports/accuracy.csv?market=&source=` | Accuracy by symbol |

Example:

```bash
curl -X POST localhost:5000/api/portfolio -H "Content-Type: application/json" \
     -d '{"symbol":"NVDA","qty":5,"buy_price":120}'
curl localhost:5000/api/portfolio
```

## Project layout

```
app.py            Flask app factory, pages + JSON API
market.py         Ticker universe (US + India), seeded history, live ticks
prediction.py     Forecast ensemble (drift/linear/AR1/momentum/fastmom, per-horizon weights) + backtest + RSI/SMA
realdata.py       Yahoo Finance (yfinance) fetch + SQLite price cache (price_history)
fundamentals.py   Yahoo fetch+cache: fundamentals, earnings (+surprises), dividends, news, options summary/chains, IV snapshots
backtest.py       SMA/RSI/MACD/Bollinger backtests + split-half optimizers (shared runner, fees/slippage)
db.py             SQLite store (watchlist + holdings + alerts + notifications + snapshots + users)
alerts.py         Alert condition/distance/status evaluation logic
tracking.py       Prediction logging, walk-forward backfill, accuracy/calibration scoring, digest/portfolio analytics
planner.py        SIP / goal planner math
auth.py           PBKDF2 password hashing, API keys, VAPID keypairs
Dockerfile        Production image (gunicorn, 1 worker)
templates/        base / index / stock / portfolio / predictions / alerts / screener / accuracy / login / register pages
static/css|js/    Styles, market, predictions & screener tables, chart, stock & portfolio pages
tests/            unittest suites for market engine, prediction model and API
stock.db          Created on first run (git-ignored)
```

> ⚠️ Yahoo Finance data may be delayed and is for demonstration/learning —
> not investment advice, and not connected to a real broker or exchange feed.
> Simulated fallback prices are likewise not real market data.
