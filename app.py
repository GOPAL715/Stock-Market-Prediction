"""Stock market tracker — Flask app.

Run:  python app.py   then open http://127.0.0.1:5000
Set STOCK_MARKET_MODE=simulated|auto|real to choose the data source
(default when run as a script: auto — Yahoo Finance where available,
simulated fallback per symbol).
"""

import csv
import functools
import hashlib
import hmac
import io
import json
import math
import os
import queue
import urllib.request
import re
import secrets
from zoneinfo import ZoneInfo
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from flask import (Flask, Response, g, jsonify, redirect, render_template,
                   request, session, url_for)

from alerts import CONDITIONS, condition_met, enrich as enrich_alert
from backtest import (bollinger_breakout, custom_strategy,
                      custom_strategy_ohlc, eval_strategy_expr,
                      export_strategy_json, validate_strategy_json,
                      walk_forward_bollinger, walk_forward_custom,
                      walk_forward_macd, walk_forward_rsi, walk_forward_sma,
                      macd_strategy,
                      optimize_bollinger,
                      optimize_macd, optimize_rsi, optimize_sma,
                      rsi_mean_reversion, sma_crossover)
from auth import (LoginThrottle, generate_api_key, generate_vapid_keypair,
                  hash_api_key, hash_password, verify_password)
from db import Store, get_store
from fundamentals import (FundamentalsCache, fetch_dividends as _fetch_dividends_yahoo,
                          fetch_earnings as _fetch_earnings_yahoo,
                          fetch_earnings_history as _fetch_earnings_history_yahoo,
                          fetch_earnings_surprises as _fetch_earnings_surprises_yahoo,
                          fetch_fii_dii as _fetch_fii_dii_yahoo,
                          fetch_financials as _fetch_financials_yahoo,
                          fetch_fundamentals as _fetch_fundamentals_yahoo,
                          fetch_nse_supplement as _fetch_nse_supplement_yahoo,
                          fetch_shareholding as _fetch_shareholding_yahoo,
                          latest_statement_ratios,
                          fetch_news as _fetch_news_yahoo,
                          fetch_options_chain as _fetch_options_chain_yahoo,
                          fetch_index_options_chain as _fetch_index_options_chain_yahoo,
                          fetch_corporate_actions as _fetch_corp_actions_yahoo,
                          fetch_quarterly_financials as _fetch_quarterly_yahoo,
                          fetch_insider_transactions as _fetch_insider_yahoo,
                          fetch_institutional_holders as _fetch_holders_yahoo,
                          fetch_options_summary as _fetch_options_yahoo,
                          options_analytics,
                          fetch_segments, peer_comparison)
from narratives import (build_facts, generate_narrative_result,
                        is_llm_enabled, local_model_adapter)
from market import MarketEngine
from workspaces import ROLES, role_allows
from perf import TTLCache
from i18n import (SUPPORTED_CURRENCIES, SUPPORTED_LOCALES, catalogue,
                  convert_fx, format_currency)
from tax import tax_report
from security import RateLimiter, new_csrf_token, verify_csrf
from observability import MetricsRegistry
from seasonality import analyze_seasonality
from realdata import INDEX_OPTIONS
import prediction as _prediction_mod
from planner import required_sip, sip_projection
from prediction import HORIZONS, monte_carlo_fan, predict_symbol, widening_factor
from tracking import backfill as backfill_predictions
from tracking import evaluate as evaluate_log
from tracking import (compare_series, compare_snapshots, correlation_matrix, paper_portfolio_risk,
                      dividend_income, diversification_benefit, earnings_coverage,
                      surprise_streak, trending_news, earnings_events,
                      earnings_event_stats, iv_stats,
                      realized_vol_pct, rebalance_backtest, sector_rotation,
                      target_revision_pct,
                      earnings_move,
                      portfolio_optimize,
                      earnings_reactions,
                      interval_calibration,
                      log_live_predictions, market_breadth, breadth_advance_decline,
                      maturing_schedule,
                      model_accuracy,
                      momentum_leaderboard, most_correlated_peers, multi_timeframe,
                      eval_screener_dsl, paper_summary, parse_broker_csv,
                      parse_screener_dsl, portfolio_backtest,
                      portfolio_health, portfolio_mean_variance, portfolio_optimize,
                      portfolio_risk,
                      prediction_history_rows,
                      relative_accuracy,
                      relative_bucket_accuracy, rows_from_payload,
                      STRESS_SCENARIOS, beta_vs_benchmark, stress_test_portfolio)


def _nth_weekday(year, month, weekday, n):
    """Date of the n-th weekday (Mon=0) of a month."""
    from datetime import date as _date

    d = _date(year, month, 1)
    offset = (weekday - d.weekday()) % 7
    return d + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year, month, weekday):
    from datetime import date as _date

    if month == 12:
        nxt = _date(year + 1, 1, 1)
    else:
        nxt = _date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter_sunday(year):
    """Western Easter (Anonymous Gregorian computus)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 30
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    from datetime import date as _date

    return _date(year, month, day)


def _us_holidays(year):
    from datetime import date as _date

    july4 = _date(year, 7, 4)
    july4_obs = (july4 + timedelta(days=1) if july4.weekday() == 6
                 else july4 - timedelta(days=1) if july4.weekday() == 5 else july4)
    christmas = _date(year, 12, 25)
    christmas_obs = (christmas + timedelta(days=1) if christmas.weekday() == 6
                     else christmas - timedelta(days=1) if christmas.weekday() == 5
                     else christmas)
    return {
        _date(year, 1, 1), _nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3),
        _easter_sunday(year) - timedelta(days=2), _last_weekday(year, 5, 0),
        _date(year, 6, 19), july4_obs, _nth_weekday(year, 9, 0, 1),
        _nth_weekday(year, 11, 3, 4), christmas_obs,
    }


_IN_HOLIDAYS = {
    # Approximate NSE/BSE holidays (major ones) for 2026-2027.
    "2026-01-26", "2026-03-20", "2026-11-08", "2026-11-09",
    "2027-01-26", "2027-03-10", "2027-10-28",
}


def market_status(now_utc=None):
    """Open/closed per market right now (weekends + approx holiday calendars)."""
    now_utc = now_utc or datetime.now(ZoneInfo("UTC"))
    out = {}
    sessions = {
        "US": (ZoneInfo("America/New_York"), (9, 30), (16, 0)),
        "IN": (ZoneInfo("Asia/Kolkata"), (9, 15), (15, 30)),
    }
    for code, (tz, open_t, close_t) in sessions.items():
        local = now_utc.astimezone(tz)
        d = local.date()
        if code == "US":
            holiday = d in _us_holidays(d.year)
        else:
            holiday = d.isoformat() in _IN_HOLIDAYS or \
                (d.month, d.day) in {(1, 26), (8, 15), (10, 2), (12, 25)}
        hhmm = (local.hour, local.minute)
        if holiday:
            reason, is_open = "holiday", False
        elif local.weekday() >= 5:
            reason, is_open = "weekend", False
        elif hhmm < open_t:
            reason, is_open = "pre-market", False
        elif hhmm >= close_t:
            reason, is_open = "after-hours", False
        else:
            reason, is_open = "open", True
        out[code] = {"open": is_open, "reason": reason,
                     "local_time": local.isoformat(timespec="seconds")}
    return out


def create_app(db_path=None, market=None, start_live=True,
               market_mode="simulated", fetcher=None, auth_required=True,
               fundamentals_fetcher=None, fundamentals_supplement_fetcher=None,
               financials_fetcher=None, shareholding_fetcher=None, flows_fetcher=None,
               earnings_fetcher=None,
               earnings_history_fetcher=None, earnings_surprise_fetcher=None,
               dividends_fetcher=None,
               indices_fetcher=None, intraday_fetcher=None, news_fetcher=None,
               options_fetcher=None, options_chain_fetcher=None,
               corp_actions_fetcher=None, quarterly_fetcher=None,
               insider_fetcher=None, holders_fetcher=None,
               broker_fetcher=None, bhavcopy_fetcher=None,
               webpush_sender=None):
    db_path = db_path or os.environ.get("STOCK_DB_PATH", "stock.db")
    app = Flask(__name__)
    # Sessions sign cookies with this — set STOCK_SECRET_KEY in production.
    app.secret_key = os.environ.get("STOCK_SECRET_KEY", "dev-only-change-me-in-production")
    app.config.update(
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    try:
        app.config["API_QUOTA_DAILY"] = max(
            1, int(os.environ.get("STOCK_API_QUOTA_DAILY", "1000")))
    except ValueError:
        app.config["API_QUOTA_DAILY"] = 1000

    def _env_int(name, default):
        try:
            return int(os.environ.get(name, default))
        except (TypeError, ValueError):
            return default

    # Security hardening (5.2): limits are on by default; CSRF is enforced
    # whenever login is required (the test/dev app with auth_required=False
    # keeps it off unless STOCK_CSRF=1 is set explicitly).
    app.config.setdefault("RATE_LIMIT_PER_MIN",
                          _env_int("STOCK_RATE_LIMIT_PER_MIN", 600))
    # CSRF defaults on for production-style apps (login required AND an
    # explicit STOCK_SECRET_KEY); tests/dev can force it with STOCK_CSRF=1.
    _csrf_default = "1" if (auth_required and os.environ.get("STOCK_SECRET_KEY")) else "0"
    app.config.setdefault("CSRF_ENABLED",
                          str(os.environ.get("STOCK_CSRF", _csrf_default)) != "0")
    app.config["RATE_LIMITERS"] = {
        "default": RateLimiter(app.config["RATE_LIMIT_PER_MIN"], 60),
        "auth": RateLimiter(_env_int("STOCK_AUTH_RATE_LIMIT_PER_MIN", 60), 60),
    }
    app.config.setdefault("CSRF_EXEMPT_ENDPOINTS", set())
    cache = None
    if market is None:
        provider = None
        if market_mode != "simulated":
            from realdata import PriceCache

            cache = PriceCache(db_path)  # shares stock.db with the Store
            provider_name = os.environ.get("STOCK_DATA_PROVIDER", "").strip()
            if provider_name:
                try:
                    from providers import discover_providers

                    provider = discover_providers().get(provider_name)
                    if provider is None:
                        app.logger.warning(
                            "Unknown STOCK_DATA_PROVIDER %r; using default",
                            provider_name)
                except Exception as exc:  # plugin discovery must not break startup
                    app.logger.warning(
                        "Data-provider discovery failed (%s); using default", exc)
        market = MarketEngine(mode=market_mode, fetcher=fetcher, cache=cache,
                              intraday_fetcher=intraday_fetcher,
                              provider=provider)
    # SQLite by default; STOCK_DATABASE_URL switches to the optional Postgres
    # backend (see README) without changing any route code.
    store = get_store(db_path)
    app.config["MARKET"] = market
    app.config["STORE"] = store
    _replica_url = os.environ.get("STOCK_REPLICA_URL", "").strip()
    if _replica_url:
        try:  # read-only routing with failover; default single-node unchanged
            store.configure_read_replica(_replica_url)
        except Exception:
            pass
    from billing import PLANS as _BILLING_PLANS
    for _pid, _plan in _BILLING_PLANS.items():
        try:
            store.upsert_plan(_pid, _plan["name"], _plan["price_usd"],
                              _plan["max_alerts"], _plan["max_api_keys"])
        except Exception:
            pass  # plan seeding is best-effort; defaults still apply

    metrics = MetricsRegistry()
    app.config["METRICS"] = metrics
    _started_at = time.time()

    @app.before_request
    def _metrics_start():
        g._metrics_started = time.perf_counter()

    @app.after_request
    def _metrics_record(resp):
        started = getattr(g, "_metrics_started", None)
        if started is not None:
            metrics.observe("http_request_ms",
                            (time.perf_counter() - started) * 1000)
            status_class = f"{resp.status_code // 100}xx"
            metrics.inc(f"http_{status_class}_total")
            rule = request.url_rule.rule if request.url_rule else "unmatched"
            metrics.inc(f"http_route_{rule}_{status_class}_total")
        return resp

    from jobs import JobQueue, run_screener_digest, screener_digest_path

    _n_workers = 2 if start_live else 0
    try:
        _n_workers = int(os.environ.get("STOCK_WORKER_THREADS", _n_workers))
    except ValueError:
        pass
    from scale import get_queue_adapter
    _queue_adapter = get_queue_adapter()
    job_queue = JobQueue(store, workers=_n_workers if start_live else 0,
                         metrics=metrics,
                         queue_adapter=_queue_adapter if _queue_adapter.external else None)
    job_queue.register("ping", lambda payload, progress: {"pong": True, **(payload or {})})
    from webhooks_outbox import WebhookDispatcher
    webhook_dispatcher = WebhookDispatcher(
        store, transport=app.config.get("WEBHOOK_TRANSPORT"))
    app.config["WEBHOOK_DISPATCHER"] = webhook_dispatcher
    job_queue.register(
        "webhook_delivery",
        lambda payload, progress: webhook_dispatcher.process_due(
            limit=int((payload or {}).get("limit", 100))))

    def _warehouse_export_job(payload, progress):
        from warehouse import (EXPORT_SCHEMAS, cleanup_exports, export_query,
                               write_manifest)
        payload = payload or {}
        out_dir = Path(payload.get("out_dir")
                       or app.config.get("WAREHOUSE_DIR")
                       or os.environ.get("STOCK_WAREHOUSE_DIR", "backups/warehouse"))
        sources = {
            "prices": ("SELECT symbol, date, open, high, low, close, volume "
                       "FROM price_history ORDER BY symbol, date", ()),
            "predictions": ("SELECT id, symbol, as_of_date, horizon_days, base_price, "
                            "predicted_price, signal, confidence, source "
                            "FROM prediction_log ORDER BY id", ()),
            "trades": ("SELECT id, symbol, side, qty, price, source, created_at "
                       "FROM paper_trades ORDER BY id", ()),
        }
        kinds = [k for k in (payload.get("kinds") or list(EXPORT_SCHEMAS))
                 if k in sources]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        results = {}
        for i, kind in enumerate(kinds):
            sql, params = sources[kind]
            path = Path(out_dir) / f"{kind}-{stamp}.csv"
            try:
                with store._connect() as conn:
                    info = export_query(conn, sql, params, path,
                                        EXPORT_SCHEMAS[kind])
                results[kind] = write_manifest(out_dir, kind, info)
            except Exception as exc:  # one unavailable source never kills the job
                results[kind] = {"error": str(exc)}
            progress(i + 1, len(kinds))
        results["cleanup_removed"] = cleanup_exports(
            out_dir, keep=int(payload.get("keep", 5)))
        return results

    job_queue.register("warehouse_export", _warehouse_export_job)
    app.config["JOB_QUEUE"] = job_queue
    if start_live:
        job_queue.start()

    fundamentals_cache = FundamentalsCache(db_path)
    fund_data = fundamentals_cache.load_all()
    app.config["FUNDAMENTALS"] = fund_data
    app.config["SEGMENTS_FETCHER"] = fetch_segments
    app.config["LLM_NARRATIVES_ENABLED"] = is_llm_enabled()
    app.config["NARRATIVE_ADAPTER"] = local_model_adapter
    earnings_data = fundamentals_cache.load_all_earnings()
    app.config["EARNINGS"] = earnings_data
    earnings_histories_data = fundamentals_cache.load_all_earnings_history()
    app.config["EARNINGS_HISTORY"] = earnings_histories_data
    dividends_data = fundamentals_cache.load_all_dividends()
    app.config["DIVIDENDS"] = dividends_data
    news_data = fundamentals_cache.load_all_news()
    app.config["NEWS"] = news_data
    options_data = fundamentals_cache.load_all_options()
    app.config["OPTIONS"] = options_data
    options_chain_data = fundamentals_cache.load_all_options_chains()
    app.config["OPTIONS_CHAIN"] = options_chain_data

    def _supplement_for(symbol_currency):
        """NSE industry labels for INR symbols (best-effort). Skipped when a
        fake main fetcher is injected without an explicit supplement fetcher,
        so tests never hit the real NSE API."""
        if fundamentals_supplement_fetcher is None and fundamentals_fetcher is not None:
            return {}
        fetcher = fundamentals_supplement_fetcher or _fetch_nse_supplement_yahoo
        inr = {s: c for s, c in (symbol_currency or {}).items() if c == "INR"}
        if not inr:
            return {}
        try:
            return fetcher(inr) or {}
        except Exception:
            return {}

    def _merge_supplement(row, sup_row):
        if sup_row and sup_row.get("industry") and not row.get("industry"):
            return {**row, "industry": sup_row["industry"]}
        return row

    def refresh_financials(symbol):
        """Fetch+cache annual statements (and NSE shareholding for INR);
        fill any missing Yahoo ratios on the fundamentals row from the
        latest statement year. Returns the combined payload."""
        sym = symbol.upper()
        currency = market.get(sym)["currency"]
        fetcher = financials_fetcher or _fetch_financials_yahoo
        try:
            data = fetcher({sym: currency}) or {}
        except Exception:
            data = {}
        rows = data.get(sym) or []
        if rows:
            fundamentals_cache.save_financials(sym, rows)
        if currency == "INR" and not (shareholding_fetcher is None
                                      and financials_fetcher is not None):
            sh_fetcher = shareholding_fetcher or _fetch_shareholding_yahoo
            try:
                sh_data = sh_fetcher({sym: currency}) or {}
            except Exception:
                sh_data = {}
            sh_rows = sh_data.get(sym) or []
            if sh_rows:
                fundamentals_cache.save_shareholding(sym, sh_rows)
        ratios = latest_statement_ratios(rows)
        if ratios:
            cur = fund_data.get(sym) or {}
            fill = {k: v for k, v in ratios.items() if cur.get(k) is None}
            if fill:
                fund_data[sym] = fundamentals_cache.save(sym, {**cur, **fill})
        return {"financials": fundamentals_cache.financials(sym),
                "shareholding": fundamentals_cache.shareholding(sym),
                "ratios": ratios}

    def refresh_corp_actions(symbol):
        """Fetch+cache full dividend/split history; returns the payload."""
        sym = symbol.upper()
        currency = market.get(sym)["currency"]
        fetcher = corp_actions_fetcher or _fetch_corp_actions_yahoo
        try:
            data = fetcher({sym: currency}) or {}
        except Exception:
            data = {}
        row = data.get(sym)
        if row:
            fundamentals_cache.save_corp_actions(sym, row)
        cached = fundamentals_cache.corp_actions(sym)
        return cached or {"dividends": [], "splits": [], "fetched_at": None}

    def refresh_quarterly(symbol):
        """Fetch+cache quarterly statements; returns {"quarterly": rows}."""
        sym = symbol.upper()
        currency = market.get(sym)["currency"]
        fetcher = quarterly_fetcher or _fetch_quarterly_yahoo
        try:
            data = fetcher({sym: currency}) or {}
        except Exception:
            data = {}
        rows = data.get(sym) or []
        if rows:
            fundamentals_cache.save_quarterly_financials(sym, rows)
        return {"quarterly": fundamentals_cache.quarterly_financials(sym)}

    def refresh_insider(symbol):
        sym = symbol.upper()
        currency = market.get(sym)["currency"]
        fetcher = insider_fetcher or _fetch_insider_yahoo
        try:
            data = fetcher({sym: currency}) or {}
        except Exception:
            data = {}
        rows = data.get(sym) or []
        if rows:
            fundamentals_cache.save_insider(sym, rows)
        cached = fundamentals_cache.insider(sym)
        return cached or {"transactions": [], "fetched_at": None}

    def refresh_holders(symbol):
        sym = symbol.upper()
        currency = market.get(sym)["currency"]
        fetcher = holders_fetcher or _fetch_holders_yahoo
        try:
            data = fetcher({sym: currency}) or {}
        except Exception:
            data = {}
        rows = data.get(sym) or []
        if rows:
            fundamentals_cache.save_holders(sym, rows)
        cached = fundamentals_cache.holders(sym)
        return cached or {"holders": [], "fetched_at": None}

    def refresh_fundamentals(symbol):
        fetcher = fundamentals_fetcher or _fetch_fundamentals_yahoo
        data = fetcher({symbol: market.get(symbol)["currency"]}) or {}
        row = data.get(symbol.upper())
        if not row:
            return None
        row = _merge_supplement(
            row, _supplement_for({symbol: market.get(symbol)["currency"]}).get(symbol.upper()))
        saved = fundamentals_cache.save(symbol, row)
        fund_data[symbol.upper()] = saved
        return saved

    def current_user_id():
        return getattr(g, "user_id", None) or session.get("user_id", 0)

    def plan_limit(kind):
        """Server-side plan gate: over-limit alert/key creation -> 402."""
        def deco(fn):
            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                from billing import PLANS, get_user_plan
                uid = current_user_id()
                plan = get_user_plan(store, uid)
                limits = PLANS.get(plan, PLANS["free"])
                if kind == "alerts":
                    used, cap = len(store.alerts(user_id=uid)), limits["max_alerts"]
                elif kind == "api_keys":
                    used, cap = len(store.api_keys(uid)), limits["max_api_keys"]
                else:
                    used, cap = 0, 0
                if used >= cap:
                    return jsonify(
                        error=f"{plan} plan limit reached ({kind}: {cap})",
                        code="plan_limit", plan=plan, limit=cap, used=used,
                        upgrade_url="/api/billing/checkout"), 402
                return fn(*args, **kwargs)
            return wrapper
        return deco

    @app.before_request
    def rate_limit_request():
        if request.path.startswith("/static/") or request.path in {"/sw.js", "/offline"}:
            return
        limiters = app.config["RATE_LIMITERS"]
        limiter = (limiters["auth"] if request.path in {"/login", "/register"}
                   else limiters["default"])
        key = f"{request.remote_addr or '?'}|{request.endpoint or request.path}"
        if limiter.allow(key):
            return
        retry = limiter.retry_after(key)
        resp = jsonify(error="Rate limit exceeded", code="rate_limited",
                       retry_after_seconds=retry)
        resp.headers["Retry-After"] = str(retry)
        return resp, 429

    @app.before_request
    def api_key_auth():
        key = request.headers.get("X-API-Key")
        if not key:
            return
        row = store.api_key_by_hash(hash_api_key(key))
        if row is None:
            if request.path.startswith("/api/"):
                return jsonify(error="Invalid API key"), 401
            return
        g.user_id = row["user_id"]
        g.api_key_id = row["id"]
        limit = int(app.config.get("API_QUOTA_DAILY", 1000))
        now = datetime.now()
        allowed, used = store.consume_api_quota(
            row["id"], now.date().isoformat(), limit)
        g.api_quota = (limit, used)
        if not allowed:
            retry = max(1, int((now.replace(hour=23, minute=59, second=59)
                                - now).total_seconds()) + 1)
            resp = jsonify(error="API quota exceeded", code="quota_exceeded",
                           limit=limit, used=used,
                           retry_after_seconds=retry)
            resp.headers["Retry-After"] = str(retry)
            resp.headers["X-RateLimit-Limit"] = str(limit)
            resp.headers["X-RateLimit-Remaining"] = "0"
            return resp, 429
        # Throttle last_used writes to hourly.
        stamp = row.get("last_used_at")
        try:
            stale = (not stamp or datetime.fromisoformat(stamp)
                     < datetime.now() - timedelta(hours=1))
        except ValueError:
            stale = True
        if stale:
            store.touch_api_key(row["id"])

    @app.before_request
    def require_login():
        if not auth_required:
            return
        path = request.path
        if path in {"/login", "/register", "/logout", "/api/health",
                    "/offline", "/sw.js"} \
                or path.startswith("/static/"):
            return
        if "user_id" in session and not getattr(g, "user_id", None):
            user = store.get_user(session["user_id"])
            if user is None or session.get("sv") != user["session_version"]:
                session.clear()  # revoked (password change / revoke-all / deleted)
        if "user_id" not in session and not getattr(g, "user_id", None):
            if path.startswith("/api/"):
                return jsonify(error="Login required"), 401
            return redirect(url_for("login_page", next=path))

    @app.before_request
    def csrf_protect():
        if not app.config.get("CSRF_ENABLED"):
            return
        if request.method in {"GET", "HEAD", "OPTIONS", "TRACE"}:
            return
        if request.headers.get("X-API-Key"):
            return  # documented API-token exemption (key auth is header-based)
        if request.endpoint in app.config.get("CSRF_EXEMPT_ENDPOINTS", set()):
            return  # e.g. signed provider webhooks
        submitted = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
        if not submitted and request.is_json:
            submitted = (request.get_json(silent=True) or {}).get("csrf_token")
        if not verify_csrf(session.get("csrf_token"), submitted):
            return jsonify(error="CSRF token missing or invalid",
                           code="csrf_failed"), 403

    @app.context_processor
    def csrf_context():
        token = session.get("csrf_token")
        if not token:
            token = new_csrf_token()
            session["csrf_token"] = token
        return {"csrf_token": lambda: token}

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:")
        api_path = request.path.replace("/api/v1/", "/api/", 1) if request.path.startswith(
            "/api/v1/") else request.path
        if (api_path.startswith(("/api/brokers/", "/api/broker-credentials"))
                or api_path in {"/api/broker-quote", "/api/stream"}
                or request.args.get("provider") == "upstox"):
            resp.headers["Cache-Control"] = "no-store"
            resp.headers["Referrer-Policy"] = "no-referrer"
        quota = getattr(g, "api_quota", None)
        if quota is not None:
            limit, used = quota
            resp.headers.setdefault("X-RateLimit-Limit", str(limit))
            resp.headers.setdefault("X-RateLimit-Remaining",
                                    str(max(0, limit - used)))
        return resp

    _stream_subscribers = set()
    _stream_lock = threading.Lock()

    def _publish_event(payload, user_id=None):
        with _stream_lock:
            subs = list(_stream_subscribers)
        for q, uid in subs:
            if user_id is not None and uid not in (None, user_id):
                continue
            try:
                q.put_nowait(payload)
            except queue.Full:
                pass

    _env_priv = os.environ.get("WEBPUSH_PRIVATE_KEY")
    _env_pub = os.environ.get("WEBPUSH_PUBLIC_KEY")
    if _env_priv and _env_pub:
        _vapid = {"priv": _env_priv, "pub": _env_pub, "configured": True}
    else:
        _gen_priv, _gen_pub = generate_vapid_keypair()
        _vapid = {"priv": _gen_priv, "pub": _gen_pub, "configured": False}

    def _send_web_push(user_id, payload):
        subs = store.subscriptions(user_id)
        if not subs:
            return
        data = json.dumps(payload)
        for sub in subs:
            info = {"endpoint": sub["endpoint"],
                    "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}
            try:
                if webpush_sender is not None:
                    webpush_sender(info, data)
                else:
                    from pywebpush import webpush as _wp

                    _wp(subscription_info=info, data=data,
                        vapid_private_key=_vapid["priv"],
                        vapid_claims={"sub": "mailto:stock-tracker@example.com"},
                        timeout=5)
            except Exception:
                pass  # push failures never affect in-app delivery

    def _fire_webhook(user_id, payload):
        url = store.get_setting(user_id, "webhook_url", "")
        if not url:
            return
        try:
            event_type = payload.get("type") or payload.get("kind") or "notification"
            delivery = webhook_dispatcher.enqueue(user_id, url, event_type, payload)
        except Exception:
            return  # webhook failures never affect delivery

        def _deliver():
            try:
                webhook_dispatcher.attempt(delivery["id"])
            except Exception:
                pass  # recorded as pending/dead-letter, never raised

        threading.Thread(target=_deliver, daemon=True).start()

    def _send_telegram(user_id, text):
        raw = store.get_setting(user_id, "telegram_creds")
        if not raw:
            return
        try:
            from alerts import send_telegram_message
            from brokerdata import decrypt_secret
            creds = json.loads(decrypt_secret(raw, app.secret_key))
        except Exception:
            return
        if not creds.get("bot_token") or not creds.get("chat_id"):
            return
        transport = app.config.get("TELEGRAM_TRANSPORT")

        def _send():
            send_telegram_message(creds["bot_token"], creds["chat_id"],
                                  text, transport=transport)

        threading.Thread(target=_send, daemon=True).start()

    def notify_user(user_id, kind, title, body="", link=""):
        """Deliver by the user's digest_frequency setting: immediate ->
        notification now (+ webhook); daily -> pending queue (flushed
        once/day); off -> dropped (the triggering event still happened)."""
        pref = store.get_setting(user_id, "digest_frequency", "immediate")
        if pref == "daily":
            store.add_pending(user_id, kind, title, body, link)
        elif pref != "off":
            store.add_notification(user_id, kind, title, body, link)
            _fire_webhook(user_id, {
                "kind": kind, "title": title, "body": body, "link": link,
                "user_id": user_id,
                "occurred_at": datetime.now().isoformat(timespec="seconds"),
            })
            _publish_event({
                "type": "notification", "kind": kind, "title": title,
                "body": body, "link": link, "user_id": user_id,
            }, user_id=user_id)
            _send_web_push(user_id, {
                "kind": kind, "title": title, "body": body, "link": link,
            })
            _send_telegram(user_id, f"{title}\n{body}".strip())

    app.config["NOTIFY_USER"] = notify_user

    def flush_pending(user_id):
        rows = store.pending(user_id)
        for r in rows:
            store.add_notification(user_id, r["kind"], r["title"], r["body"], r["link"])
        if rows:
            store.clear_pending(user_id)
        return len(rows)

    _daily_state = {"at": 0.0}

    def maybe_daily_digest(force=False):
        """Once/day: collapse each daily-pref user's pending queue into a
        single digest notification."""
        now = time.time()
        if not force and now - _daily_state["at"] < 3600:
            return False
        _daily_state["at"] = now
        created = False
        user_ids = {u["id"] for u in store.users()} | set(store.pending_user_ids())
        for uid in user_ids:
            if store.get_setting(uid, "digest_frequency", "immediate") != "daily":
                continue
            rows = store.pending(uid)
            if not rows:
                continue
            body = "\n".join(f"• {r['title']}" for r in rows)
            store.add_notification(uid, "daily_digest",
                                   f"Daily digest: {len(rows)} event(s)", body,
                                   link="/notifications")
            _fire_webhook(uid, {
                "kind": "daily_digest",
                "title": f"Daily digest: {len(rows)} event(s)",
                "body": body, "link": "/notifications", "user_id": uid,
                "events": [{"kind": r["kind"], "title": r["title"],
                            "body": r["body"], "link": r["link"]} for r in rows],
                "occurred_at": datetime.now().isoformat(timespec="seconds"),
            })
            store.clear_pending(uid)
            created = True
        return created

    def evaluate_alerts_now():
        """Fire every active alert whose condition currently holds.
        Trailing alerts first ratchet their stored peak up to the current
        price, then fire when price falls trailing_pct below that peak."""
        fired = []
        for alert in store.alerts(active_only=True):
            quote = market.get(alert["symbol"])
            if not quote:
                continue
            price = quote["price"]
            if alert["condition"] == "trailing":
                peak = max(alert.get("peak_price") or price, price)
                if alert.get("peak_price") is None or peak != alert["peak_price"]:
                    store.alert_update_peak(alert["id"], peak)
                level = peak * (1 - (alert.get("trailing_pct") or 0) / 100)
                triggered = price <= level
                detail = (f"trailing -{alert.get('trailing_pct')}% from peak {peak} "
                          f"(level {round(level, 2)}) — now {price}")
            else:
                triggered = condition_met(alert["condition"], price,
                                          alert["target_price"])
                detail = f"{alert['condition']} {alert['target_price']} — now {price}"
            if triggered:
                store.alert_mark_triggered(alert["id"], price)
                notify_user(
                    alert["user_id"], "price_alert",
                    f"Price alert triggered: {alert['symbol']}",
                    detail,
                    link=f"/stock/{alert['symbol']}")
                try:  # optional signal-following paper trade (opt-in setting)
                    if store.get_setting(alert["user_id"], "paper_auto_alerts", "0") == "1":
                        _pq = float(store.get_setting(alert["user_id"], "paper_qty", "1") or 1)
                        _side = "buy" if alert["condition"] == "above" else "sell"
                        store.paper_trade_add(
                            alert["user_id"], alert["symbol"], _side, _pq, price,
                            source="alert", note=f"from price alert #{alert['id']}")
                except Exception:
                    pass
                fired.append(alert["id"])
        return fired

    _last_live_log = {"at": 0.0}

    def maybe_log_live_predictions(force=False):
        """Hourly (throttled) background logging of today's live forecasts."""
        now = time.time()
        if not force and now - _last_live_log["at"] < 3600:
            return False
        _last_live_log["at"] = now
        try:
            log_live_predictions(market, store)
        except Exception:
            return False
        return True

    _fund_state = {"running": False}
    _earn_state = {"running": False}

    def fundamentals_due(max_age_hours=24):
        cutoff = datetime.now() - timedelta(hours=max_age_hours)
        for symbol in market.symbols():
            row = fund_data.get(symbol)
            if not row or not row.get("fetched_at"):
                return True
            try:
                if datetime.fromisoformat(row["fetched_at"]) < cutoff:
                    return True
            except ValueError:
                return True
        return False

    def fundamental_metric(symbol, metric):
        fund = fund_data.get(symbol) or {}
        if metric == "pe":
            return fund.get("pe_ratio")
        if metric == "recommendation":
            return fund.get("recommendation_mean")
        if metric == "target_upside":
            quote = market.get(symbol)
            if fund.get("target_mean") and quote and quote["price"]:
                return round((fund["target_mean"] / quote["price"] - 1) * 100, 2)
        if metric in ("rsi", "mtf_score"):
            try:
                p = get_prediction(symbol)
            except Exception:
                return None
            if metric == "rsi":
                return (p.get("indicators") or {}).get("rsi_14")
            return (p.get("multi_timeframe") or {}).get("score")
        if metric == "news_sentiment":
            items = (news_data.get(symbol.upper()) or {}).get("items") or []
            sents = [i["sentiment"] for i in items if i.get("sentiment") is not None]
            return round(sum(sents) / len(sents), 2) if sents else None
        if metric == "iv_percentile":
            try:
                stats = iv_stats(fundamentals_cache.iv_history(symbol.upper()))
            except Exception:
                return None
            return stats["iv_percentile_pct"] if stats["count"] >= 5 else None
        return None

    _fund_alert_state = {"running": False, "at": 0.0}

    def maybe_check_fundamental_alerts(force=False, threaded=False):
        """Hourly: fire fundamental alerts when their metric crosses the
        threshold in the configured direction (one-shot, then inactive)."""
        if _fund_alert_state["running"]:
            return False
        now = time.time()
        if not force and now - _fund_alert_state["at"] < 3600:
            return False
        _fund_alert_state["at"] = now

        def work():
            try:
                for alert in store.all_active_fund_alerts():
                    value = fundamental_metric(alert["symbol"], alert["metric"])
                    if value is None:
                        continue
                    prev = alert.get("last_value")
                    if prev is None:
                        store.fund_alert_update(alert["id"], value)
                        continue
                    thr = alert["threshold"]
                    crossed = (alert["direction"] == "above" and prev < thr <= value) \
                        or (alert["direction"] == "below" and prev > thr >= value)
                    if crossed:
                        notify_user(
                            alert["user_id"], "fundamental_alert",
                            f"{alert['symbol']} {alert['metric']} crossed "
                            f"{alert['direction']} {thr}: now {value}",
                            f"{alert['metric']} on {alert['symbol']} is {value} "
                            f"(threshold {thr}).",
                            link=f"/stock/{alert['symbol']}")
                        store.fund_alert_update(alert["id"], value, triggered=True)
                    else:
                        store.fund_alert_update(alert["id"], value)
            except Exception:
                pass
            finally:
                _fund_alert_state["running"] = False

        if threaded:
            _fund_alert_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    _formula_alert_state = {"running": False, "at": 0.0}

    def formula_metric(symbol, formula):
        """Latest formula value over daily closes (booleans -> 1.0/0.0)."""
        closes = market.closes(symbol.upper())
        if not closes or len(closes) < 2:
            return None
        fields = {"close": closes, "open": list(closes), "high": list(closes),
                  "low": list(closes), "volume": [0.0] * len(closes)}
        values = eval_strategy_expr(formula, fields)
        arr = values if isinstance(values, list) else [values] * len(closes)
        for v in reversed(arr):
            if v is None:
                continue
            if isinstance(v, bool):
                return 1.0 if v else 0.0
            return float(v)
        return None

    def maybe_check_formula_alerts(force=False, threaded=False):
        """Hourly: fire formula alerts when their expression crosses above
        zero (one-shot, then inactive)."""
        if _formula_alert_state["running"]:
            return False
        now = time.time()
        if not force and now - _formula_alert_state["at"] < 3600:
            return False
        _formula_alert_state["at"] = now

        def work():
            try:
                for alert in store.all_active_formula_alerts():
                    value = formula_metric(alert["symbol"], alert["formula"])
                    if value is None:
                        continue
                    prev = alert.get("last_value")
                    if prev is None:
                        store.formula_alert_update(alert["id"], value)
                        continue
                    if prev <= 0 < value:
                        notify_user(
                            alert["user_id"], "formula_alert",
                            f"Formula alert: {alert['symbol']}",
                            f"{alert['formula']} crossed above 0 — now {round(value, 4)}.",
                            link=f"/stock/{alert['symbol']}")
                        store.formula_alert_update(alert["id"], value, triggered=True)
                    else:
                        store.formula_alert_update(alert["id"], value)
            except Exception:
                pass
            finally:
                _formula_alert_state["running"] = False

        if threaded:
            _formula_alert_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    def _run_bhavcopy_import(date_iso):
        """Merge one day's official exchange bhavcopy into PriceCache."""
        from realdata import PriceCache, import_bhavcopy

        cache = PriceCache(db_path)
        if bhavcopy_fetcher is not None:
            rows = bhavcopy_fetcher(date_iso) or {}
            if rows:
                cache.save_all({s: [r] for s, r in rows.items()})
            return {"date": date_iso, "imported_symbols": len(rows)}
        from market import UNIVERSE as _U

        name_map = {re.sub(r"[^A-Z0-9]", "", (meta[0] or "").upper()): sym
                    for sym, meta in _U.items()}
        return import_bhavcopy(cache, date_iso, name_to_symbol=name_map)

    _bhav_state = {"running": False, "at": 0.0}

    def maybe_refresh_bhavcopy(force=False, threaded=False):
        """Daily background bhavcopy import (throttled to 12h)."""
        if _bhav_state["running"]:
            return False
        now = time.time()
        if not force and now - _bhav_state["at"] < 12 * 3600:
            return False
        _bhav_state["at"] = now

        def work():
            try:
                _run_bhavcopy_import(datetime.now().date().isoformat())
            except Exception:
                pass
            finally:
                _bhav_state["running"] = False

        if threaded:
            _bhav_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    def maybe_refresh_fundamentals(force=False, threaded=False):
        """Refresh fundamentals when missing/stale (>24h). Background ticks
        run it on a thread so a ~20s Yahoo fetch never stalls the loop."""
        if _fund_state["running"]:
            return False
        if not force and not fundamentals_due():
            return False

        def work():
            try:
                fetcher = fundamentals_fetcher or _fetch_fundamentals_yahoo
                quotes = market.list_all()
                data = fetcher({q["symbol"]: q["currency"] for q in quotes}) or {}
                sup = _supplement_for({q["symbol"]: q["currency"] for q in quotes})
                for sym, row in data.items():
                    fund_data[sym.upper()] = fundamentals_cache.save(
                        sym, _merge_supplement(row, sup.get(sym.upper())))
            except Exception:
                pass
            finally:
                _fund_state["running"] = False

        if threaded:
            _fund_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    def sector_leaders(horizon=30):
        """Strongest vs-sector performer per (sector, market) group."""
        groups = {}
        for quote in market.list_all():
            try:
                p = get_prediction(quote["symbol"])
            except ValueError:
                continue
            rel = ((p.get("sector_relative") or {}).get("by_horizon") or {}).get(str(horizon))
            if not rel:
                continue
            cand = {
                "sector": quote["sector"], "country": quote["country"],
                "symbol": quote["symbol"], "name": quote["name"],
                "relative_change_pct": rel["relative_change_pct"],
                "signal": rel["signal"],
                "change_pct": next(e["change_pct"] for e in p["predictions"]
                                   if e["horizon_days"] == horizon),
            }
            key = (quote["sector"], quote["country"])
            if key not in groups or cand["relative_change_pct"] > groups[key]["relative_change_pct"]:
                groups[key] = cand
        return sorted(groups.values(),
                      key=lambda r: r["relative_change_pct"], reverse=True)

    def build_digest_payload(user_id, horizon=30, group_id=None):
        rows = store.prediction_log(user_id=user_id)
        symbols = {r["symbol"] for r in rows}
        meta = {s: market.get(s) for s in symbols}
        dated = {s: market.dated_closes(s) for s in symbols}
        ev = evaluate_log(rows, dated, meta)
        return {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "horizon_days": horizon,
            "watchlist": watchlist_digest_rows(user_id=user_id, group_id=group_id),
            "portfolio_forecast": portfolio_forecast_result(horizon, user_id=user_id),
            "sector_leaders": sector_leaders(horizon),
            "accuracy": {
                "total": ev["total"], "matured": ev["matured"],
                "pending": ev["pending"],
                "directional_accuracy_pct": ev["directional_accuracy_pct"],
                "mape_pct": ev["mape_pct"],
            },
        }

    def generate_snapshot(user_id, horizon=30):
        prev_snaps = store.digest_snapshots(user_id, limit=1)
        payload = build_digest_payload(user_id, horizon)
        snap = store.save_digest_snapshot(user_id, horizon, payload)
        if prev_snaps:  # notify on sector-leadership changes vs last week
            comp = compare_snapshots(prev_snaps[0]["payload"], payload)
            for lead in comp["sector_leaders"]:
                if lead["prev_symbol"] and lead["curr_symbol"] \
                        and lead["prev_symbol"] != lead["curr_symbol"]:
                    store.add_notification(
                        user_id, "sector_leader",
                        f"Sector leader changed: {lead['sector']} ({lead['country']})",
                        f"{lead['prev_symbol']} → {lead['curr_symbol']} "
                        f"(vs peers {lead['curr_relative_change_pct']}%)",
                        link=f"/stock/{lead['curr_symbol']}")
            for jump in comp["iv_changes"]:
                store.add_notification(
                    user_id, "iv_jump",
                    f"IV percentile jumped: {jump['symbol']}",
                    f"{jump['prev_percentile']} → {jump['curr_percentile']} "
                    f"(Δ {jump['delta']:+}pts)",
                    link=f"/stock/{jump['symbol']}")
            for chg in comp["upside_changes"]:
                store.add_notification(
                    user_id, "upside_change",
                    f"Analyst upside changed: {chg['symbol']}",
                    f"{chg['prev_upside_pct']:+}% → {chg['curr_upside_pct']:+}% "
                    f"(Δ {chg['delta']:+}pts)",
                    link=f"/stock/{chg['symbol']}")
            for chg in comp["rec_changes"]:
                store.add_notification(
                    user_id, "rec_change",
                    f"Analyst recommendation changed: {chg['symbol']}",
                    f"{chg['prev_recommendation']} → {chg['curr_recommendation']} "
                    f"(Δ {chg['delta']:+})",
                    link=f"/stock/{chg['symbol']}")
            for swing in comp["sentiment_changes"]:
                store.add_notification(
                    user_id, "sentiment_swing",
                    f"News sentiment swung: {swing['symbol']}",
                    f"{swing['prev_sentiment']} → {swing['curr_sentiment']} "
                    f"(Δ {swing['delta']:+})",
                    link=f"/stock/{swing['symbol']}")
            for chg in comp["mtf_changes"]:
                store.add_notification(
                    user_id, "mtf_change",
                    f"MTF alignment changed: {chg['symbol']}",
                    f"{chg['prev_alignment']} ({chg['prev_score']}) → "
                    f"{chg['curr_alignment']} ({chg['curr_score']})",
                    link=f"/stock/{chg['symbol']}")
        return snap

    _last_snapshot_check = {"at": 0.0}

    def maybe_snapshot_digest(force=False):
        """Weekly snapshot per registered user (checked hourly by the tick)."""
        now = time.time()
        if not force and now - _last_snapshot_check["at"] < 3600:
            return False
        _last_snapshot_check["at"] = now
        created = False
        for user in store.users():
            snaps = store.digest_snapshots(user["id"], limit=1)
            due = force or not snaps
            if snaps and not due:
                try:
                    stamp = datetime.fromisoformat(snaps[0]["created_at"])
                    due = stamp < datetime.now() - timedelta(days=7)
                except ValueError:
                    due = True
            if due:
                generate_snapshot(user["id"])
                created = True
        return created

    def earnings_days(symbol):
        """(row, days_to_earnings|None) for a symbol from the cache."""
        row = earnings_data.get(symbol.upper())
        if not row or not row.get("next_earnings_date"):
            return row, None
        try:
            d = datetime.strptime(row["next_earnings_date"], "%Y-%m-%d").date()
        except ValueError:
            return row, None
        return row, (d - datetime.now().date()).days

    def refresh_earnings(symbol):
        fetcher = earnings_fetcher or _fetch_earnings_yahoo
        data = fetcher({symbol: market.get(symbol)["currency"]}) or {}
        row = data.get(symbol.upper())
        if not row:
            return None
        saved = fundamentals_cache.save_earnings(symbol, row)
        earnings_data[symbol.upper()] = saved
        return saved

    def maybe_refresh_earnings(force=False, threaded=False):
        """Refresh earnings dates when missing or >7 days old."""
        if _fund_state["running"] or _earn_state["running"]:
            return False
        cutoff = datetime.now() - timedelta(days=7)
        due = force
        if not due:
            for symbol in market.symbols():
                row = earnings_data.get(symbol)
                if not row or not row.get("fetched_at"):
                    due = True
                    break
                try:
                    if datetime.fromisoformat(row["fetched_at"]) < cutoff:
                        due = True
                        break
                except ValueError:
                    due = True
                    break
        if not due:
            return False

        def work():
            try:
                fetcher = earnings_fetcher or _fetch_earnings_yahoo
                quotes = market.list_all()
                data = fetcher({q["symbol"]: q["currency"] for q in quotes}) or {}
                for sym, row in data.items():
                    earnings_data[sym.upper()] = fundamentals_cache.save_earnings(sym, row)
            except Exception:
                pass
            finally:
                _earn_state["running"] = False

        if threaded:
            _earn_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    _div_state = {"running": False}

    def refresh_dividend(symbol):
        fetcher = dividends_fetcher or _fetch_dividends_yahoo
        data = fetcher({symbol: market.get(symbol)["currency"]}) or {}
        row = data.get(symbol.upper())
        if not row:
            return None
        saved = fundamentals_cache.save_dividend(symbol, row)
        dividends_data[symbol.upper()] = saved
        return saved

    def maybe_refresh_dividends(force=False, threaded=False):
        if _div_state["running"]:
            return False
        cutoff = datetime.now() - timedelta(days=7)
        due = force
        if not due:
            for symbol in market.symbols():
                row = dividends_data.get(symbol)
                if not row or not row.get("fetched_at"):
                    due = True
                    break
                try:
                    if datetime.fromisoformat(row["fetched_at"]) < cutoff:
                        due = True
                        break
                except ValueError:
                    due = True
                    break
        if not due:
            return False

        def work():
            try:
                fetcher = dividends_fetcher or _fetch_dividends_yahoo
                quotes = market.list_all()
                data = fetcher({q["symbol"]: q["currency"] for q in quotes}) or {}
                for sym, row in data.items():
                    dividends_data[sym.upper()] = fundamentals_cache.save_dividend(sym, row)
            except Exception:
                pass
            finally:
                _div_state["running"] = False

        if threaded:
            _div_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    _signal_state = {"running": False, "at": 0.0}

    def maybe_check_signal_flips(force=False, threaded=False):
        """Hourly: compare each watched stock's 30d signal with the stored
        state; notify the user when it flips to/from Bullish/Bearish."""
        if _signal_state["running"]:
            return False
        now = time.time()
        if not force and now - _signal_state["at"] < 3600:
            return False
        _signal_state["at"] = now

        def work():
            try:
                user_ids = set(store.watchlist_user_ids())
                user_ids.update(u["id"] for u in store.users())
                for uid in user_ids:
                    watched = store.watchlist(uid)
                    if not watched:
                        continue
                    state = store.signal_state(uid)
                    pred_state = store.pred_state(uid)
                    for sym in watched:
                        try:
                            p = get_prediction(sym)
                        except Exception:
                            continue
                        new = p["signals"]["30"]
                        cur30 = next((e["change_pct"] for e in p["predictions"]
                                      if e["horizon_days"] == 30), None)
                        old = state.get(sym)
                        if old is None:
                            store.set_signal_state(uid, sym, new)
                            if cur30 is not None:
                                store.set_pred_state(uid, sym, cur30)
                            continue
                        if old != new and (old in ("Bullish", "Bearish")
                                           or new in ("Bullish", "Bearish")):
                            notify_user(
                                uid, "signal_flip",
                                f"Signal flip: {sym} {old} → {new} (30d)",
                                f"30d forecast signal changed on {sym}.",
                                link=f"/stock/{sym}")
                        store.set_signal_state(uid, sym, new)
                        if cur30 is not None:
                            prev_change = pred_state.get(sym)
                            if prev_change is not None \
                                    and abs(cur30 - prev_change) >= 5:
                                notify_user(
                                    uid, "prediction_shift",
                                    f"{sym} 30d forecast shifted "
                                    f"{prev_change:+.1f}% → {cur30:+.1f}%",
                                    f"30d predicted change moved by "
                                    f"{cur30 - prev_change:+.1f} points on {sym}.",
                                    link=f"/stock/{sym}")
                            store.set_pred_state(uid, sym, cur30)
            except Exception:
                pass
            finally:
                _signal_state["running"] = False

        if threaded:
            _signal_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    _news_state = {"running": False}

    def refresh_options(symbol):
        fetcher = options_fetcher or _fetch_options_yahoo
        data = fetcher({symbol: market.get(symbol)["currency"]}) or {}
        row = data.get(symbol.upper())
        if not row:
            return None
        saved = fundamentals_cache.save_options(symbol, row)
        options_data[symbol.upper()] = saved
        try:  # IV history for percentile stats (best-effort)
            fundamentals_cache.record_iv_snapshot(
                symbol, row.get("atm_iv_pct"),
                realized_vol_pct(market.closes(symbol.upper())))
        except Exception:
            pass
        return saved

    def refresh_news(symbol):
        fetcher = news_fetcher or _fetch_news_yahoo
        data = fetcher({symbol: market.get(symbol)["currency"]}) or {}
        items = data.get(symbol.upper())
        if not items:
            return None
        saved = fundamentals_cache.save_news(symbol, items)
        news_data[symbol.upper()] = saved
        return saved

    def maybe_refresh_news(force=False, threaded=False):
        if _news_state["running"]:
            return False
        cutoff = datetime.now() - timedelta(hours=6)
        due = force
        if not due:
            for symbol in market.symbols():
                row = news_data.get(symbol)
                if not row or not row.get("fetched_at"):
                    due = True
                    break
                try:
                    if datetime.fromisoformat(row["fetched_at"]) < cutoff:
                        due = True
                        break
                except ValueError:
                    due = True
                    break
        if not due:
            return False

        def work():
            try:
                fetcher = news_fetcher or _fetch_news_yahoo
                quotes = market.list_all()
                data = fetcher({q["symbol"]: q["currency"] for q in quotes}) or {}
                for sym, items in data.items():
                    news_data[sym.upper()] = fundamentals_cache.save_news(sym, items)
            except Exception:
                pass
            finally:
                _news_state["running"] = False

        if threaded:
            _news_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    _options_state = {"running": False, "at": 0.0}

    def maybe_refresh_options(force=False, threaded=False):
        """Every 6h: refresh US options summaries (records IV snapshots).
        US-only (no provider chains for IN symbols); throttled to hourly
        attempts so symbols without options don't retrigger every tick."""
        if _options_state["running"]:
            return False
        now = time.time()
        if not force and now - _options_state["at"] < 3600:
            return False
        cutoff = datetime.now() - timedelta(hours=6)
        due = force
        if not due:
            for q in market.list_all(market="US"):
                row = options_data.get(q["symbol"])
                if not row or not row.get("fetched_at"):
                    due = True
                    break
                try:
                    if datetime.fromisoformat(row["fetched_at"]) < cutoff:
                        due = True
                        break
                except ValueError:
                    due = True
                    break
        if not due:
            return False
        _options_state["at"] = now

        def work():
            try:
                for q in market.list_all(market="US"):
                    refresh_options(q["symbol"])
            except Exception:
                pass
            finally:
                _options_state["running"] = False

        if threaded:
            _options_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    _backup_state = {"running": False, "at": 0.0}

    def _write_backup_file():
        """Write one timestamped backup (and prune >30d). Returns its Path."""
        outdir = Path(os.environ.get("STOCK_BACKUP_DIR", "backups"))
        outdir.mkdir(parents=True, exist_ok=True)
        dest = outdir / f"stock-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
        src = sqlite3.connect(db_path)
        try:
            dst = sqlite3.connect(dest)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        cutoff = time.time() - 30 * 24 * 3600
        for old in outdir.glob("stock-*.db"):
            try:
                if old.stat().st_mtime < cutoff:
                    old.unlink()
            except OSError:
                pass
        return dest

    def maybe_daily_backup(force=False, threaded=False):
        """Daily SQLite backup into STOCK_BACKUP_DIR (default ./backups),
        pruning files older than 30 days. Uses the online-backup API."""
        if _backup_state["running"]:
            return False
        now = time.time()
        if not force and now - _backup_state["at"] < 3600:
            return False
        _backup_state["at"] = now
        outdir = Path(os.environ.get("STOCK_BACKUP_DIR", "backups"))

        def _due():
            if force:
                return True
            files = sorted(outdir.glob("stock-*.db")) if outdir.exists() else []
            if not files:
                return True
            return time.time() - files[-1].stat().st_mtime > 24 * 3600

        if not _due():
            return False

        def work():
            try:
                _write_backup_file()
                store.prune_logs()  # retention sweep alongside the backup
            except Exception:
                pass
            finally:
                _backup_state["running"] = False

        if threaded:
            _backup_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    _target_state = {"running": False, "at": 0.0}

    def maybe_check_target_alerts(force=False, threaded=False):
        """Hourly: notify when a watched stock crosses its analyst mean
        target (either direction) vs the stored crossing state."""
        if _target_state["running"]:
            return False
        now = time.time()
        if not force and now - _target_state["at"] < 3600:
            return False
        _target_state["at"] = now

        def work():
            try:
                user_ids = set(store.watchlist_user_ids())
                user_ids.update(u["id"] for u in store.users())
                for uid in user_ids:
                    for sym in store.watchlist(uid):
                        target = (fund_data.get(sym) or {}).get("target_mean")
                        quote = market.get(sym)
                        if not target or not quote:
                            continue
                        above = quote["price"] >= target
                        prev = store.target_state(uid, sym)
                        if prev is None:
                            store.set_target_state(uid, sym, above)
                            continue
                        if prev != above:
                            direction = "above" if above else "below"
                            notify_user(
                                uid, "analyst_target",
                                f"{sym} crossed {direction} analyst target {target}",
                                f"Price {quote['price']} is now {direction} "
                                f"the mean analyst target {target}.",
                                link=f"/stock/{sym}")
                        store.set_target_state(uid, sym, above)
            except Exception:
                pass
            finally:
                _target_state["running"] = False

        if threaded:
            _target_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    def process_webhook_deliveries(threaded=False):
        def work():
            try:
                webhook_dispatcher.process_due()
            except Exception:
                pass  # retries stay pending; never break the scheduler

        if threaded:
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
    _screener_digest_state = {"date": None, "job_id": None}

    def maybe_screener_digest(force=False, threaded=False):
        """Once per day: enqueue the deterministic screener digest job.

        Skips enqueueing when today's artifact already exists (or when this
        process already scheduled today's run). The job itself is also
        idempotent per day, so duplicate enqueues produce no duplicate file.
        """
        today = datetime.now().date().isoformat()
        if not force and _screener_digest_state.get("date") == today:
            return False
        out_dir = app.config.get("SCREENER_DIGEST_OUT_DIR") \
            or os.environ.get("STOCK_DIGEST_DIR", "backups")
        mf = str(app.config.get("SCREENER_DIGEST_MARKET")
                 or os.environ.get("STOCK_DIGEST_MARKET", "ALL")).upper()
        if mf not in {"ALL", "US", "IN"}:
            mf = "ALL"
        if screener_digest_path(mf, today, out_dir).exists() and not force:
            _screener_digest_state["date"] = today
            return False
        try:
            top_n = int(app.config.get("SCREENER_DIGEST_TOP_N", 10) or 10)
        except (TypeError, ValueError):
            top_n = 10
        filters = app.config.get("SCREENER_DIGEST_FILTERS") or {}
        payload = {
            "market": mf,
            "filters": filters if isinstance(filters, dict) else {},
            "top_n": top_n,
            "channel": str(app.config.get("SCREENER_DIGEST_CHANNEL") or "file"),
            "date": today,
            "out_dir": out_dir,
        }
        row = job_queue.enqueue(0, "screener_digest", payload)
        _screener_digest_state.update(date=today, job_id=row.get("id"))
        return True

    app.config["SCREENER_DIGEST"] = maybe_screener_digest

    def _on_tick():
        evaluate_alerts_now()
        process_webhook_deliveries(threaded=True)
        maybe_log_live_predictions()
        maybe_refresh_fundamentals(threaded=True)
        maybe_refresh_earnings(threaded=True)
        maybe_refresh_dividends(threaded=True)
        maybe_refresh_news(threaded=True)
        maybe_refresh_options(threaded=True)
        maybe_snapshot_digest()
        maybe_precompute_relative(threaded=True)
        maybe_check_signal_flips(threaded=True)
        maybe_daily_digest()
        maybe_screener_digest(threaded=True)
        maybe_check_fundamental_alerts(threaded=True)
        maybe_check_formula_alerts(threaded=True)
        _fn = app.config.get("CHECK_STRATEGY_ALERTS")
        if _fn:
            _fn(threaded=True)
        _fn = app.config.get("CHECK_OI_ALERTS")
        if _fn:
            _fn(threaded=True)
        maybe_refresh_bhavcopy(threaded=True)
        _publish_event({"type": "tick"})
        maybe_daily_backup(threaded=True)
        maybe_check_target_alerts(threaded=True)

    market.on_tick = _on_tick
    app.config["EVALUATE_ALERTS"] = evaluate_alerts_now
    app.config["LOG_LIVE_PREDICTIONS"] = maybe_log_live_predictions
    app.config["REFRESH_FUNDAMENTALS"] = maybe_refresh_fundamentals
    app.config["REFRESH_EARNINGS"] = maybe_refresh_earnings
    app.config["REFRESH_DIVIDENDS"] = maybe_refresh_dividends
    app.config["REFRESH_NEWS"] = maybe_refresh_news
    app.config["REFRESH_OPTIONS_SCHEDULED"] = maybe_refresh_options
    app.config["SNAPSHOT_DIGEST"] = maybe_snapshot_digest
    if start_live:
        market.start()

    # Predictions are recomputed at most once a minute per symbol
    # (live ticks arrive every few seconds; a forecast need not chase them).
    _pred_cache = {}
    _sector_cache = {}

    def enrich_sector_relative(symbol, payload, quote):
        """Add 'sector_relative': predicted out/underperformance vs the
        equal-weight basket of same-sector peers in the same market."""
        try:
            closes, peers = market.peer_basket_closes(symbol)
            if not closes:
                payload["sector_relative"] = None
                return payload
            key = (quote["sector"], quote["country"], symbol)
            hit = _sector_cache.get(key)
            if hit and hit[0] > time.time():
                basket = hit[1]
            else:
                basket = predict_symbol("SECTOR", closes)
                _sector_cache[key] = (time.time() + 900, basket)
            # Suppress signals at horizons where measured relative-signal
            # accuracy is poor (<45% with enough origins) — evidence first.
            try:
                racc = cached_relative_accuracy(quote["country"])
            except Exception:
                racc = None
            rel_by_h = {}
            for e in payload["predictions"]:
                h = e["horizon_days"]
                be = next(x for x in basket["predictions"]
                          if x["horizon_days"] == h)
                rel = round(((1 + e["change_pct"] / 100)
                             / (1 + be["change_pct"] / 100) - 1) * 100, 2)
                sig = ("Outperform" if rel > 1 else
                       "Underperform" if rel < -1 else "Neutral")
                acc_row = ((racc or {}).get("by_horizon") or {}).get(str(h)) or {}
                acc = acc_row.get("directional_accuracy_pct")
                suppressed = (acc is not None and acc < 45
                              and (acc_row.get("matured") or 0) >= 30)
                if suppressed:
                    sig = "Inconclusive"
                rel_by_h[str(h)] = {
                    "sector_predicted_change_pct": be["change_pct"],
                    "relative_change_pct": rel, "signal": sig,
                    "backtest_directional_accuracy_pct": acc,
                    "suppressed": suppressed,
                }
            payload["sector_relative"] = {
                "sector": quote["sector"], "peers": peers,
                "by_horizon": rel_by_h, "signal_30d": rel_by_h["30"]["signal"],
            }
        except Exception:
            payload["sector_relative"] = None
        # Beta vs the equal-weight country basket (252d log-returns).
        try:
            from tracking import _pearson

            basket = market.country_basket_dated(quote["country"]) or []
            stock_map = dict(market.dated_closes(symbol) or [])
            basket_map = dict(basket)
            common = sorted(set(stock_map) & set(basket_map))[-253:]
            if len(common) > 100:
                xs = [math.log(basket_map[common[i]] / basket_map[common[i - 1]])
                      for i in range(1, len(common))]
                ys = [math.log(stock_map[common[i]] / stock_map[common[i - 1]])
                      for i in range(1, len(common))]
                mx = sum(xs) / len(xs)
                var = sum((x - mx) ** 2 for x in xs)
                beta = None
                if var > 0:
                    my = sum(ys) / len(ys)
                    beta = round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var, 3)
                payload["beta_vs_country"] = {
                    "beta": beta, "correlation": _pearson(xs, ys),
                    "lookback_days": len(xs),
                }
            else:
                payload["beta_vs_country"] = None
        except Exception:
            payload["beta_vs_country"] = None
        try:
            payload["multi_timeframe"] = multi_timeframe(market, symbol)
        except Exception:
            payload["multi_timeframe"] = None
        return payload

    def enrich_earnings(symbol, payload):
        """Add 'earnings': next/last results dates, which horizons cross the
        next one, and widen those horizons' intervals (log space, factor
        calibrated to the stock's historical EPS surprise magnitude) when
        earnings fall inside them or were reported within 7 days."""
        row = earnings_data.get(symbol.upper()) or {}
        today = datetime.now().date()

        def _parse(v):
            try:
                return datetime.strptime(v, "%Y-%m-%d").date() if v else None
            except ValueError:
                return None

        next_d = _parse(row.get("next_earnings_date"))
        last_d = _parse(row.get("last_earnings_date"))
        days_to = (next_d - today).days if next_d else None
        days_since = (today - last_d).days if last_d else None
        # Expected earnings-day move from cached history (no fetching here).
        hist_dates = earnings_histories_data.get(symbol.upper())
        payload["earnings_move"] = (earnings_move(market, symbol, hist_dates)
                                     if hist_dates else None)
        _oi = options_data.get(symbol.upper())
        if _oi:
            _oi = dict(_oi)  # copy: RV fields are derived per-payload, not cached
            _rv = (payload.get("indicators") or {}).get("volatility_30d_annualized_pct")
            _iv = _oi.get("atm_iv_pct")
            if _iv is not None and _rv:
                _oi["realized_vol_30d_pct"] = _rv
                _oi["iv_rv_ratio"] = round(_iv / _rv, 2)
                _oi["iv_rv_spread_pct"] = round(_iv - _rv, 1)
            try:
                _stats = iv_stats(fundamentals_cache.iv_history(symbol.upper()))
                if _stats["count"] >= 5:
                    _oi["iv_percentile_pct"] = _stats["iv_percentile_pct"]
                    _oi["iv_history_count"] = _stats["count"]
            except Exception:
                pass
        payload["options_implied"] = _oi
        # Next ex-dividend from cache (no fetching here).
        payload["dividend"] = (dividend_payload(symbol.upper())
                               if symbol.upper() in dividends_data else None)
        if days_to is None and days_since is None:
            payload["earnings"] = None
            return payload
        post_window = days_since is not None and days_since <= 7
        sur = row.get("avg_abs_surprise_pct")
        factor = widening_factor(sur)
        payload["earnings"] = {
            "next_date": row.get("next_earnings_date"),
            "days_to": days_to,
            "eps_estimate": row.get("eps_estimate"),
            "last_date": row.get("last_earnings_date"),
            "days_since": days_since,
            "last_surprise_pct": row.get("last_surprise_pct"),
            "avg_abs_surprise_pct": row.get("avg_abs_surprise_pct"),
            "post_earnings_window": post_window,
            "widening_factor": round(factor, 2),
            "crosses_horizon": {str(h): days_to is not None and days_to <= h
                                for h in HORIZONS},
        }
        for e in payload["predictions"]:
            crossing = days_to is not None and days_to <= e["horizon_days"]
            e["earnings_risk"] = ("post-earnings" if post_window
                                  else "earnings in horizon" if crossing else None)
            e["earnings_widening_factor"] = round(factor, 2)
            if (post_window or crossing) and e["low"] > 0 and e["predicted_price"] > 0:
                pred = e["predicted_price"]
                e["low"] = round(pred * math.exp(math.log(e["low"] / pred) * factor), 2)
                e["high"] = round(pred * math.exp(math.log(e["high"] / pred) * factor), 2)
        return payload

    def get_prediction(symbol, fresh=False):
        if not fresh:
            hit = _pred_cache.get(symbol)
            if hit and hit[0] > time.time():
                return hit[1]
        try:  # disk cache survives restarts (same 900s TTL as memory)
            disk = None if fresh else store.get_cached_prediction(symbol)
        except Exception:
            disk = None
        if disk is not None:
            _pred_cache[symbol] = (time.time() + 900, disk)
            return disk
        quote = market.get(symbol)
        payload = predict_symbol(symbol, market.closes(symbol),
                                 quote["price"], quote=quote)
        payload = enrich_sector_relative(symbol, payload, quote)
        payload = enrich_earnings(symbol, payload)
        try:
            payload["monte_carlo_fan"] = monte_carlo_fan(market.closes(symbol))
        except Exception:
            payload["monte_carlo_fan"] = None
        try:  # log the live forecast for later accuracy scoring (best-effort)
            dated = market.dated_closes(symbol)
            if dated:
                store.log_predictions(rows_from_payload(
                    symbol, payload, dated[-1][0], "live",
                    user_id=current_user_id()))
        except Exception:
            pass
        _pred_cache[symbol] = (time.time() + 900, payload)
        try:
            store.set_cached_prediction(symbol, payload)
        except Exception:
            pass
        return payload

    # -- pages -----------------------------------------------------------
    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/stock/<symbol>")
    def stock_page(symbol):
        quote = market.get(symbol)
        if quote is None:
            return "Unknown symbol", 404
        return render_template("stock.html", quote=quote)

    @app.get("/portfolio")
    def portfolio_page():
        return render_template("portfolio.html")

    @app.get("/predictions")
    def predictions_page():
        return render_template("predictions.html")

    @app.get("/alerts")
    def alerts_page():
        return render_template("alerts.html")

    @app.get("/notifications")
    def notifications_page():
        return render_template("notifications.html")

    @app.get("/screener")
    def screener_page():
        return render_template("screener.html")

    @app.get("/accuracy")
    def accuracy_page():
        return render_template("accuracy.html")

    @app.get("/digest")
    def digest_page():
        return render_template("digest.html")

    @app.get("/learn")
    def learn_page():
        return render_template("learn.html")

    @app.get("/data-quality")
    def data_quality_page():
        return render_template("data_quality.html")

    # -- auth --------------------------------------------------------------
    def _safe_next(target):
        if target and target.startswith("/") and not target.startswith("//"):
            return target
        return "/"

    def audit(action, detail="", target="", before=None, after=None):
        try:
            store.log_action(current_user_id(), action, detail)
        except Exception:
            pass
        try:
            store.audit_append(current_user_id(),
                               session.get("username") or "user", action,
                               target=target, before=before, after=after,
                               payload={"detail": str(detail)[:500]})
        except Exception:
            # Auditing must never block the request it is recording.
            app.logger.warning("audit chain append failed for %s", action,
                               exc_info=True)

    def _start_session(user):
        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        full = store.get_user(user["id"])
        session["sv"] = full["session_version"] if full else user.get("session_version", 1)
        session.permanent = True

    @app.get("/login")
    def login_page():
        return render_template("login.html", error=None,
                               next=request.args.get("next", "/"))

    login_throttle = LoginThrottle()
    app.config["LOGIN_THROTTLE"] = login_throttle

    @app.post("/login")
    def login_submit():
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        nxt = _safe_next(request.form.get("next") or request.args.get("next"))
        throttle_key = (request.remote_addr or "?", username.lower())
        if login_throttle.locked(throttle_key):
            return render_template(
                "login.html", error="Too many failed attempts — try again in a minute.",
                next=nxt), 429
        user = store.get_user_by_name(username)
        if not user or not verify_password(password, user["password_hash"]):
            login_throttle.record_failure(throttle_key)
            return render_template("login.html", error="Invalid username or password",
                                   next=nxt), 401
        login_throttle.record_success(throttle_key)
        _start_session(user)
        audit("login")
        return redirect(nxt)

    @app.get("/register")
    def register_page():
        return render_template("register.html", error=None)

    @app.post("/register")
    def register_submit():
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
            return render_template(
                "register.html",
                error="Username must be 3–32 letters, digits or underscores"), 400
        if len(password) < 8:
            return render_template(
                "register.html", error="Password must be at least 8 characters"), 400
        if store.get_user_by_name(username):
            return render_template(
                "register.html", error="That username is taken"), 400
        uid = store.create_user(username, hash_password(password))
        _start_session({"id": uid, "username": username})
        audit("register", username)
        return redirect("/")

    @app.get("/logout")
    def logout():
        audit("logout")
        _stop_upstox_stream(current_user_id())
        session.clear()
        return redirect(url_for("login_page"))

    # -- API: market data --------------------------------------------------
    @app.get("/api/health")
    def health():
        return jsonify(status="ok", symbols=len(market.symbols()),
                       mode=market.mode, real_symbols=len(market.real_symbols),
                       simulated_symbols=len(market.symbols()) - len(market.real_symbols),
                       cached_symbols=cache.count_symbols() if cache else 0,
                       prediction_logs=store.prediction_log_count())

    @app.get("/metrics")
    def metrics_endpoint():
        snap = metrics.snapshot()
        snap["uptime_seconds"] = round(time.time() - _started_at, 1)
        return jsonify(mode=market.mode, **snap)

    _stocks_cache = TTLCache(maxsize=64, ttl_s=3.0)

    @app.get("/api/stocks")
    def api_stocks():
        query = request.args.get("q", "")
        sort = request.args.get("sort", "change_pct")
        order = request.args.get("order", "desc")
        market_filter = request.args.get("market", "ALL")
        key = (query, sort, order, market_filter)
        rows = _stocks_cache.get(key)
        if rows is None:
            rows = market.list_all(query=query, sort=sort, order=order,
                                   market=market_filter)
            _stocks_cache.set(key, rows)
        watched = set(store.watchlist(current_user_id()))
        # Copy: per-user fields must never leak into the shared cache.
        return jsonify([{
            **row,
            "watched": row["symbol"] in watched,
            "atm_iv_pct": (options_data.get(row["symbol"]) or {}).get("atm_iv_pct"),
        } for row in rows])

    @app.get("/api/stocks/<symbol>")
    def api_stock(symbol):
        quote = market.get(symbol)
        if quote is None:
            return jsonify(error="Unknown symbol"), 404
        quote["watched"] = quote["symbol"] in store.watchlist(current_user_id())
        quote["atm_iv_pct"] = (options_data.get(quote["symbol"]) or {}).get("atm_iv_pct")
        return jsonify(quote)

    @app.get("/api/stocks/<symbol>/history")
    def api_history(symbol):
        fmt = request.args.get("format", "close").lower()
        if fmt not in {"close", "ohlc"}:
            return jsonify(error="format must be close or ohlc"), 400
        agg = request.args.get("agg", "day").lower()
        if agg not in {"day", "week", "month"}:
            return jsonify(error="agg must be day, week or month"), 400
        if fmt == "ohlc":
            series = market.ohlc(symbol, request.args.get("range", "1M"),
                                 agg=None if agg == "day" else agg)
        else:
            series = market.history(symbol, request.args.get("range", "1M"))
        if series is None:
            return jsonify(error="Unknown symbol"), 404
        return jsonify(series=series, format=fmt, agg=agg)

    # -- API: predictions -----------------------------------------------------
    @app.get("/api/stocks/<symbol>/prediction")
    def api_prediction(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        try:
            payload = get_prediction(symbol.upper(),
                                     fresh=request.args.get("refresh") == "1")
        except ValueError as exc:
            return jsonify(error=str(exc)), 422
        payload = {**payload, "selected_horizon_days": horizon,
                   "selected_signal": payload["signals"][str(horizon)]}
        return jsonify(payload)

    @app.get("/api/stocks/<symbol>/narrative")
    def api_stock_narrative(symbol):
        sym = symbol.upper()
        if not market.has(sym):
            return jsonify(error="Unknown symbol"), 404
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        try:
            payload = get_prediction(sym)
        except ValueError as exc:
            return jsonify(error=str(exc)), 422
        facts = build_facts(payload, fundamentals=fund_data.get(sym),
                            horizon_days=horizon)
        result = generate_narrative_result(
            facts,
            enabled=app.config.get("LLM_NARRATIVES_ENABLED"),
            adapter=app.config.get("NARRATIVE_ADAPTER"))
        return jsonify(symbol=sym, horizon_days=horizon, facts=facts, **result)

    def parse_market_horizon():
        """(market_filter, horizon, error_response_or_None) from query args."""
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return None, None, (jsonify(error="market must be ALL, US or IN"), 400)
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return None, None, (jsonify(
                error=f"horizon must be one of {list(HORIZONS)}"), 400)
        return market_filter, horizon, None

    def prediction_rows(market_filter, horizon):
        rows = []
        for quote in market.list_all(market=market_filter):
            try:
                p = get_prediction(quote["symbol"])
            except ValueError:
                continue  # too little history for this symbol right now
            entry = next(x for x in p["predictions"] if x["horizon_days"] == horizon)
            rows.append({
                "symbol": quote["symbol"], "name": quote["name"],
                "currency": quote["currency"], "country": quote["country"],
                "market": quote["market"], "price": quote["price"],
                "data_source": quote["data_source"], "real": quote["real"],
                **entry,
                "signal": p["signals"][str(horizon)],
                "confidence": p["confidence"],
                "sector_relative_change_pct": (
                    ((p.get("sector_relative") or {}).get("by_horizon") or {})
                    .get(str(horizon), {}).get("relative_change_pct")),
                "sector_relative_signal": (
                    ((p.get("sector_relative") or {}).get("by_horizon") or {})
                    .get(str(horizon), {}).get("signal")),
                "next_earnings_date": (p.get("earnings") or {}).get("next_date"),
                "days_to_earnings": (p.get("earnings") or {}).get("days_to"),
                "directional_accuracy_pct":
                    p["backtest"]["ensemble"]["directional_accuracy_pct"],
                "atm_iv_pct": (options_data.get(quote["symbol"]) or {}).get("atm_iv_pct"),
            })
        rows.sort(key=lambda r: r["change_pct"], reverse=True)
        return rows

    @app.get("/api/predictions")
    def api_predictions():
        market_filter, horizon, err = parse_market_horizon()
        if err:
            return err
        return jsonify(horizon_days=horizon, market=market_filter,
                       predictions=prediction_rows(market_filter, horizon))

    # -- API: watchlist -----------------------------------------------------
    @app.get("/api/watchlist")
    def api_watchlist():
        return jsonify([market.get(s) for s in store.watchlist(current_user_id())
                        if market.get(s) is not None])

    @app.post("/api/watchlist")
    def api_watchlist_add():
        symbol = (request.get_json(silent=True) or {}).get("symbol", "")
        if not market.has(sym := str(symbol).upper()):
            return jsonify(error="Unknown symbol"), 400
        store.watchlist_add(sym, user_id=current_user_id())
        return jsonify(symbol=sym, watched=True), 201

    @app.delete("/api/watchlist/<symbol>")
    def api_watchlist_remove(symbol):
        store.watchlist_remove(symbol.upper(), user_id=current_user_id())
        return jsonify(symbol=symbol.upper(), watched=False)

    def watchlist_digest_rows(user_id=None, group_id=None):
        """One-glance summary of the user's watchlist: live quote, 30d
        forecast, and the nearest active price alert (if any)."""
        uid = current_user_id() if user_id is None else user_id
        evaluate_alerts_now()
        alerts_by_symbol = {}
        for a in store.alerts(user_id=uid):
            if not a["active"]:
                continue
            q = market.get(a["symbol"])
            if q is None:
                continue
            signed = (q["price"] - a["target_price"]) / a["target_price"] * 100
            cand = {"condition": a["condition"], "target_price": a["target_price"],
                    "distance_pct": round(signed, 2)}
            cur = alerts_by_symbol.get(a["symbol"])
            if cur is None or abs(signed) < abs(cur["distance_pct"]):
                alerts_by_symbol[a["symbol"]] = cand
        rows = []
        watched = store.watchlist(uid)
        if group_id is not None:
            grp = store.group(group_id, uid)
            members = set(grp["symbols"]) if grp else set()
            watched = [s for s in watched if s in members]
        for sym in watched:
            quote = market.get(sym)
            if quote is None:
                continue
            row = {
                "symbol": sym, "name": quote["name"], "country": quote["country"],
                "currency": quote["currency"], "sector": quote["sector"],
                "price": quote["price"], "day_change_pct": quote["change_pct"],
                "predicted_price": None, "change_pct_30d": None,
                "signal": None, "confidence": None,
                "mtf_alignment": None, "mtf_score": None,
                "news_sentiment": None, "news_headlines": 0,
                "atm_iv_pct": None, "iv_percentile_pct": None,
                "earnings_avg_abs_reaction_pct": None,
                "earnings_avg_drift5_pct": None,
                "last_eps_surprise_pct": (earnings_data.get(sym) or {}).get("last_surprise_pct"),
                "analyst_recommendation": (fund_data.get(sym) or {}).get("recommendation_mean"),
                "analyst_count": (fund_data.get(sym) or {}).get("analyst_count"),
                "target_upside_pct": None,
                "dividend_yield": (fund_data.get(sym) or {}).get("dividend_yield"),
                "pe_ratio": (fund_data.get(sym) or {}).get("pe_ratio"),
                "eps_surprise_streak": 0,
                "nearest_alert": alerts_by_symbol.get(sym),
            }
            try:
                p = get_prediction(sym)
                e = next(x for x in p["predictions"] if x["horizon_days"] == 30)
                row.update(predicted_price=e["predicted_price"],
                           change_pct_30d=e["change_pct"],
                           signal=p["signals"]["30"], confidence=p["confidence"])
                _mtf = p.get("multi_timeframe") or {}
                row.update(mtf_alignment=_mtf.get("alignment"),
                           mtf_score=_mtf.get("score"))
            except ValueError:
                pass
            try:
                _items = (news_data.get(sym) or {}).get("items") or []
                _sents = [i["sentiment"] for i in _items
                          if i.get("sentiment") is not None]
                row.update(
                    news_sentiment=round(sum(_sents) / len(_sents), 2) if _sents else None,
                    news_headlines=len(_items))
            except Exception:
                pass
            try:
                _oi = options_data.get(sym) or {}
                if _oi.get("atm_iv_pct") is not None:
                    row["atm_iv_pct"] = _oi["atm_iv_pct"]
                    _st = iv_stats(fundamentals_cache.iv_history(sym))
                    if _st["count"] >= 5:
                        row["iv_percentile_pct"] = _st["iv_percentile_pct"]
            except Exception:
                pass
            try:
                row["eps_surprise_streak"] = surprise_streak(
                    fundamentals_cache.earnings_surprises(sym))
            except Exception:
                pass
            try:
                _fund = fund_data.get(sym) or {}
                if _fund.get("target_mean") and quote["price"]:
                    row["target_upside_pct"] = round(
                        (_fund["target_mean"] / quote["price"] - 1) * 100, 2)
            except Exception:
                pass
            try:
                _hd = earnings_histories_data.get(sym)
                if _hd:
                    _es = earnings_event_stats(earnings_events(market, sym, _hd))
                    row["earnings_avg_abs_reaction_pct"] = _es["avg_abs_reaction_pct"]
                    row["earnings_avg_drift5_pct"] = _es["avg_drift5_pct"]
            except Exception:
                pass
            rows.append(row)
        return rows

    @app.get("/api/watchlist/groups")
    def api_groups():
        return jsonify(store.groups(current_user_id()))

    @app.post("/api/watchlist/groups")
    def api_group_create():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        if not name or len(name) > 60:
            return jsonify(error="name is required (max 60 chars)"), 400
        uid = current_user_id()
        if any(g["name"] == name for g in store.groups(uid)):
            return jsonify(error="A group with that name exists"), 400
        return jsonify(store.create_group(uid, name)), 201

    @app.delete("/api/watchlist/groups/<int:group_id>")
    def api_group_delete(group_id):
        if store.group(group_id, current_user_id()) is None:
            return jsonify(error="Unknown group"), 404
        store.delete_group(group_id, current_user_id())
        return jsonify(id=group_id, removed=True)

    @app.post("/api/watchlist/groups/<int:group_id>/members")
    def api_group_add_member(group_id):
        data = request.get_json(silent=True) or {}
        sym = str(data.get("symbol", "")).upper()
        if store.group(group_id, current_user_id()) is None:
            return jsonify(error="Unknown group"), 404
        if not market.has(sym):
            return jsonify(error="Unknown symbol"), 400
        store.group_add_member(group_id, current_user_id(), sym)
        return jsonify(store.group(group_id, current_user_id())), 201

    @app.delete("/api/watchlist/groups/<int:group_id>/members/<symbol>")
    def api_group_remove_member(group_id, symbol):
        if store.group(group_id, current_user_id()) is None:
            return jsonify(error="Unknown group"), 404
        store.group_remove_member(group_id, current_user_id(), symbol.upper())
        return jsonify(store.group(group_id, current_user_id()))

    @app.post("/api/watchlist/import")
    def api_watchlist_import():
        data = request.get_json(silent=True) or {}
        csv_text = data.get("csv")
        if not isinstance(csv_text, str) or not csv_text.strip():
            return jsonify(error="csv text is required"), 400
        uid = current_user_id()
        before = set(store.watchlist(uid))
        added, unknown = 0, []
        for line in csv_text.splitlines()[:1000]:
            token = line.split(",")[0].strip().strip('"').upper()
            if not token or token == "SYMBOL":
                continue
            if not market.has(token):
                unknown.append(token)
                continue
            if token not in before:
                store.watchlist_add(token, user_id=uid)
                before.add(token)
                added += 1
        return jsonify(added=added, unknown=unknown)

    @app.get("/api/watchlist/digest")
    def api_watchlist_digest():
        group_id = request.args.get("group_id")
        if group_id:
            try:
                group_id = int(group_id)
            except ValueError:
                return jsonify(error="group_id must be a number"), 400
            if store.group(group_id, current_user_id()) is None:
                return jsonify(error="Unknown group"), 404
        else:
            group_id = None
        return jsonify(watchlist_digest_rows(group_id=group_id))

    # -- API: portfolio -------------------------------------------------------
    def portfolio_rows():
        rows = []
        for h in store.holdings(current_user_id()):
            quote = market.get(h["symbol"])
            if quote is not None:
                rows.append((h, quote))
        return rows

    def usdinr_rate():
        """Cached USDINR rate from the indices snapshot (None until warmed)."""
        for row in _index_cache.get("data", []):
            if row.get("symbol") == "USDINR=X":
                return row.get("price")
        return None

    def portfolio_summary():
        holdings, total_value, total_cost = [], 0.0, 0.0
        for h, quote in portfolio_rows():
            value = quote["price"] * h["qty"]
            cost = h["avg_buy_price"] * h["qty"]
            total_value += value
            total_cost += cost
            holdings.append({
                **h,
                "name": quote["name"],
                "sector": quote["sector"], "country": quote["country"],
                "currency": quote["currency"],
                "price": quote["price"],
                "value": round(value, 2),
                "pnl": round(value - cost, 2),
                "pnl_pct": round((value - cost) / cost * 100, 2) if cost else 0.0,
            })
        for h in holdings:
            h["weight_pct"] = round(h["value"] / total_value * 100, 2) if total_value else 0.0
        pnl = total_value - total_cost
        rate = usdinr_rate()
        usd_value = sum(h["value"] for h in holdings if h["currency"] == "USD")
        inr_value = sum(h["value"] for h in holdings if h["currency"] == "INR")
        return {
            "holdings": holdings,
            "total_value": round(total_value, 2),
            "total_cost": round(total_cost, 2),
            "total_pnl": round(pnl, 2),
            "total_pnl_pct": round(pnl / total_cost * 100, 2) if total_cost else 0.0,
            "fx_rate_usdinr": rate,
            "total_value_inr": round(inr_value + usd_value * rate, 2) if rate else None,
            "total_value_usd": round(usd_value + inr_value / rate, 2) if rate else None,
        }

    @app.get("/api/portfolio")
    def api_portfolio():
        return jsonify(portfolio_summary())

    def portfolio_forecast_result(horizon, user_id=None):
        uid = current_user_id() if user_id is None else user_id
        holdings, by_currency = [], {}
        conf_wsum, conf_wchange = {}, {}  # currency -> Σweight, Σweight·value·change%
        for h in store.holdings(uid):
            quote = market.get(h["symbol"])
            if quote is None:
                continue
            try:
                p = get_prediction(h["symbol"])
            except ValueError:
                continue  # not enough history to forecast this holding
            e = next(x for x in p["predictions"] if x["horizon_days"] == horizon)
            qty = h["qty"]
            row = {
                "symbol": h["symbol"], "name": quote["name"],
                "currency": quote["currency"], "country": quote["country"],
                "qty": qty, "avg_buy_price": h["avg_buy_price"],
                "price": quote["price"], "value": round(quote["price"] * qty, 2),
                "predicted_price": e["predicted_price"],
                "predicted_value": round(e["predicted_price"] * qty, 2),
                "change_pct": e["change_pct"],
                "low_value": round(e["low"] * qty, 2),
                "high_value": round(e["high"] * qty, 2),
                "forecast_change": round(e["predicted_price"] * qty - quote["price"] * qty, 2),
                "signal": p["signals"][str(horizon)],
                "confidence": p["confidence"],
            }
            holdings.append(row)
            # Totals are only meaningful within one currency (USD vs INR).
            bucket = by_currency.setdefault(quote["currency"], {
                "currency": quote["currency"], "holdings": 0,
                "value": 0.0, "predicted_value": 0.0,
                "low_value": 0.0, "high_value": 0.0,
            })
            bucket["holdings"] += 1
            for key in ("value", "predicted_value", "low_value", "high_value"):
                bucket[key] += row[key]
            cw = {"High": 3, "Medium": 2, "Low": 1}[row["confidence"]]
            cur = quote["currency"]
            conf_wsum[cur] = conf_wsum.get(cur, 0.0) + cw * row["value"]
            conf_wchange[cur] = conf_wchange.get(cur, 0.0) + cw * row["value"] * row["change_pct"]
        for bucket in by_currency.values():
            for key in ("value", "predicted_value", "low_value", "high_value"):
                bucket[key] = round(bucket[key], 2)
            bucket["change_pct"] = round(
                (bucket["predicted_value"] / bucket["value"] - 1) * 100, 2) \
                if bucket["value"] else 0.0
            bucket["forecast_change"] = round(
                bucket["predicted_value"] - bucket["value"], 2)
            cur = bucket["currency"]
            bucket["confidence_weighted_change_pct"] = round(
                conf_wchange.get(cur, 0.0) / conf_wsum[cur], 2) if conf_wsum.get(cur) else 0.0
        holdings.sort(key=lambda r: r["predicted_value"], reverse=True)
        rate = usdinr_rate()
        combined = None
        if rate:
            usd_pred = by_currency.get("USD", {}).get("predicted_value", 0.0)
            inr_pred = by_currency.get("INR", {}).get("predicted_value", 0.0)
            combined = {
                "INR": round(inr_pred + usd_pred * rate, 2),
                "USD": round(usd_pred + inr_pred / rate, 2),
            }
        return {"horizon_days": horizon, "holdings": holdings,
                "by_currency": by_currency,
                "fx_rate_usdinr": rate, "combined_predicted": combined,
                "disclaimer": "Statistical forecast — not financial advice."}

    @app.get("/api/portfolio/forecast")
    def api_portfolio_forecast():
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        return jsonify(portfolio_forecast_result(horizon))

    def drift_result():
        """Equal-weight drift report per currency: target = group value / n."""
        summary = portfolio_summary()
        groups = {}
        for h in summary["holdings"]:
            groups.setdefault(h["currency"], []).append(h)
        by_currency = {}
        for cur, rows in groups.items():
            total = sum(r["value"] for r in rows)
            target = total / len(rows) if rows else 0.0
            enriched = []
            for r in rows:
                enriched.append({
                    "symbol": r["symbol"], "name": r["name"], "currency": cur,
                    "qty": r["qty"], "price": r["price"], "value": r["value"],
                    "target_value": round(target, 2),
                    "weight_pct": round(r["value"] / total * 100, 2) if total else 0.0,
                    "drift_pct": round((r["value"] - target) / target * 100, 2) if target else 0.0,
                    "suggested_trade": round(target - r["value"], 2),
                })
            by_currency[cur] = {"group_value": round(total, 2),
                                "holdings_count": len(rows), "holdings": enriched}
        return {"by_currency": by_currency,
                "generated_at": datetime.now().isoformat(timespec="seconds")}

    @app.get("/api/portfolio/drift")
    def api_portfolio_drift():
        return jsonify(drift_result())

    @app.get("/api/portfolio/rebalance.csv")
    def report_rebalance():
        drift = drift_result()
        rows = []
        for cur, group in drift["by_currency"].items():
            for h in group["holdings"]:
                amt = abs(h["suggested_trade"])
                rows.append({
                    **h, "country": market.get(h["symbol"])["country"],
                    "action": "BUY" if h["suggested_trade"] > 0.005 else
                              "SELL" if h["suggested_trade"] < -0.005 else "HOLD",
                    "qty_estimate": round(amt / h["price"], 4) if h["price"] else 0,
                    "amount": round(amt, 2),
                })
        return csv_response("rebalance-orders.csv",
                            ["symbol", "name", "country", "currency", "action",
                             "qty_estimate", "price", "amount", "value",
                             "target_value", "drift_pct", "weight_pct"], rows)

    @app.get("/api/portfolio/sector-allocation")
    def api_sector_allocation():
        summary = portfolio_summary()
        rate = usdinr_rate()
        by_currency = {}
        combined = {}
        for h in summary["holdings"]:
            bucket = by_currency.setdefault(h["currency"], {})
            ent = bucket.setdefault(h["sector"], {"sector": h["sector"], "value": 0.0})
            ent["value"] = round(ent["value"] + h["value"], 2)
            if rate:
                usd_value = h["value"] if h["currency"] == "USD" else h["value"] / rate
                cent = combined.setdefault(h["sector"],
                                           {"sector": h["sector"], "value": 0.0})
                cent["value"] = round(cent["value"] + usd_value, 2)
        for bucket in by_currency.values():
            total = sum(e["value"] for e in bucket.values())
            for e in bucket.values():
                e["weight_pct"] = round(e["value"] / total * 100, 2) if total else 0.0
        combined_list = None
        if rate and combined:
            total = sum(e["value"] for e in combined.values())
            combined_list = sorted(
                ({**e, "weight_pct": round(e["value"] / total * 100, 2) if total else 0.0}
                 for e in combined.values()),
                key=lambda e: e["value"], reverse=True)
        return jsonify(by_currency=by_currency, combined_usd=combined_list,
                       fx_rate_usdinr=rate)

    @app.get("/api/portfolio/risk")
    def api_portfolio_risk():
        summary = portfolio_summary()
        return jsonify(generated_at=datetime.now().isoformat(timespec="seconds"),
                       **portfolio_risk(market, summary["holdings"]))

    @app.get("/api/paper-trades/risk")
    def api_paper_trades_risk():
        try:
            conf = float(request.args.get("confidence", 0.95) or 0.95)
            thresh = float(request.args.get("threshold", 0.25) or 0.25)
        except (TypeError, ValueError):
            return jsonify(error="confidence and threshold must be numbers"), 400
        if not 0.5 <= conf < 1.0:
            return jsonify(error="confidence must be in [0.5, 1.0)"), 400
        return jsonify(paper_portfolio_risk(market, store, user_id=current_user_id(),
                                            confidence=conf, concentration_threshold=thresh))

    @app.get("/api/portfolio/tax-buckets")
    def api_tax_buckets():
        """Unrealised gains split ≤365d vs >365d holding period, per currency.
        Holding-period buckets are indicative only — not tax advice."""
        today = datetime.now().date()
        rows, groups = [], {}
        for h, quote in portfolio_rows():
            bought = (h.get("bought_at") or "")[:10]
            try:
                days = (today - datetime.strptime(bought, "%Y-%m-%d").date()).days \
                    if bought else None
            except ValueError:
                days = None
            bucket = "long (>365d)" if days is not None and days > 365 else "short (≤365d)"
            value = round(quote["price"] * h["qty"], 2)
            cost = round(h["avg_buy_price"] * h["qty"], 2)
            gain = round(value - cost, 2)
            rows.append({
                "symbol": h["symbol"], "name": quote["name"],
                "country": quote["country"], "currency": quote["currency"],
                "bought_at": bought or None, "holding_days": days,
                "bucket": bucket, "cost": cost, "value": value, "gain": gain,
            })
            g = groups.setdefault(quote["currency"], {}).setdefault(
                bucket, {"cost": 0.0, "value": 0.0, "gain": 0.0, "holdings": 0})
            g["cost"] = round(g["cost"] + cost, 2)
            g["value"] = round(g["value"] + value, 2)
            g["gain"] = round(g["gain"] + gain, 2)
            g["holdings"] += 1
        return jsonify(by_currency=groups, holdings=rows,
                       disclaimer="Holding-period buckets are indicative only — not tax advice.")

    @app.get("/api/portfolio/rebalance-backtest")
    def api_portfolio_rebalance_backtest():
        freq = (request.args.get("freq") or "monthly").lower()
        if freq not in {"monthly", "quarterly", "semiannual", "annual"}:
            return jsonify(error="freq must be monthly, quarterly, semiannual or annual"), 400
        try:
            fee = float(request.args.get("fee", 0.1))
            slip = float(request.args.get("slippage", 0) or 0)
        except (TypeError, ValueError):
            return jsonify(error="fee/slippage must be numbers"), 400
        if not 0 <= fee <= 5:
            return jsonify(error="fee must be between 0 and 5 (%)"), 400
        if not 0 <= slip <= 5:
            return jsonify(error="slippage must be between 0 and 5 (%)"), 400
        summary = portfolio_summary()
        return jsonify(freq=freq, **rebalance_backtest(
            market, summary["holdings"], freq=freq, fee_pct=fee,
            slippage_pct=slip))

    @app.get("/api/portfolio/backtest")
    def api_portfolio_backtest():
        strategy = (request.args.get("strategy") or "sma").lower()
        if strategy not in {"sma", "rsi", "macd", "bollinger", "custom"}:
            return jsonify(error="strategy must be sma, rsi, macd, bollinger or custom"), 400
        entry_expr = request.args.get("entry", "")
        exit_expr = request.args.get("exit", "")
        try:
            fast = int(request.args.get("fast", 20))
            slow = int(request.args.get("slow", 50))
            fee = float(request.args.get("fee", 0.1))
            period = int(request.args.get("period", 14))
            oversold = float(request.args.get("oversold", 30))
            overbought = float(request.args.get("overbought", 70))
            mult = float(request.args.get("mult", 2.0))
            signal = int(request.args.get("signal", 9))
            slip = float(request.args.get("slippage", 0) or 0)
        except ValueError:
            return jsonify(error="backtest parameters must be numbers (fast/slow/period/signal integers)"), 400
        if strategy == "sma" and not (2 <= fast < slow <= 250):
            return jsonify(error="Require 2 <= fast < slow <= 250"), 400
        if strategy == "rsi" and not (2 <= period <= 50):
            return jsonify(error="period must be between 2 and 50"), 400
        if strategy == "bollinger" and not (2 <= period <= 100):
            return jsonify(error="period must be between 2 and 100"), 400
        if not 0 <= fee <= 5:
            return jsonify(error="fee must be between 0 and 5 (%)"), 400
        if not 0 <= slip <= 5:
            return jsonify(error="slippage must be between 0 and 5 (%)"), 400
        summary = portfolio_summary()
        try:
            def _pflag(v):
                return v is True or str(v).lower() in ("1", "true", "on")

            def _ppct(name):
                return float(request.args.get(name, 0) or 0)

            result = portfolio_backtest(
                market, summary["holdings"], fast=fast, slow=slow, fee_pct=fee,
                strategy=strategy, period=period, oversold=oversold,
                overbought=overbought, mult=mult, signal=signal,
                slippage_pct=slip, entry_expr=entry_expr, exit_expr=exit_expr,
                allow_short=_pflag(request.args.get("short")),
                pyramiding=_pflag(request.args.get("pyramid")),
                exec_mode=(request.args.get("exec") or "close").lower(),
                stop_loss_pct=_ppct("sl"), take_profit_pct=_ppct("tp"),
                trailing_pct=_ppct("trail"), limit_entry_pct=_ppct("limit"),
                commission_per_share=_ppct("cps"))
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(generated_at=datetime.now().isoformat(timespec="seconds"),
                       strategy=strategy, **result)

    @app.get("/api/portfolio/health")
    def api_portfolio_health():
        return jsonify(**portfolio_health(portfolio_summary()["holdings"]))

    @app.get("/api/portfolio/dividend-income")
    def api_dividend_income():
        summary = portfolio_summary()
        return jsonify(generated_at=datetime.now().isoformat(timespec="seconds"),
                       **dividend_income(summary["holdings"], dividends_data, fund_data))

    @app.get("/api/portfolio/diversification")
    def api_portfolio_diversification():
        summary = portfolio_summary()
        return jsonify(**diversification_benefit(market, summary["holdings"]))

    @app.get("/api/portfolio/backtest/optimize")
    def api_portfolio_backtest_optimize():
        try:
            fee = float(request.args.get("fee", 0.1))
            slip = float(request.args.get("slippage", 0) or 0)
        except ValueError:
            return jsonify(error="fee/slippage must be numbers"), 400
        if not 0 <= fee <= 5:
            return jsonify(error="fee must be between 0 and 5 (%)"), 400
        if not 0 <= slip <= 5:
            return jsonify(error="slippage must be between 0 and 5 (%)"), 400
        strategy = (request.args.get("strategy") or "sma").lower()
        if strategy not in {"sma", "rsi", "macd", "bollinger"}:
            return jsonify(error="strategy must be sma, rsi, macd or bollinger"), 400
        sort_by = (request.args.get("sort") or "return").lower()
        if sort_by not in {"return", "sharpe", "sortino", "calmar", "robust"}:
            return jsonify(error="sort must be return, sharpe, sortino, calmar or robust"), 400
        summary = portfolio_summary()
        return jsonify(strategy=strategy, sort=sort_by,
                       **portfolio_optimize(market, summary["holdings"],
                                            fee_pct=fee, strategy=strategy,
                                            slippage_pct=slip, sort_by=sort_by))

    @app.get("/api/portfolio/optimize")
    def api_portfolio_optimize():
        summary = portfolio_summary()
        return jsonify(**portfolio_mean_variance(market, summary["holdings"]))

    @app.post("/api/portfolio")
    def api_holding_add():
        data = request.get_json(silent=True) or {}
        symbol = str(data.get("symbol", "")).upper()
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        try:
            qty = float(data["qty"])
            buy_price = float(data.get("buy_price") or market.get(symbol)["price"])
        except (KeyError, TypeError, ValueError):
            return jsonify(error="qty (number) is required"), 400
        if qty <= 0 or buy_price <= 0:
            return jsonify(error="qty and buy_price must be positive"), 400
        store.holding_add(symbol, qty, buy_price, user_id=current_user_id())
        return jsonify(symbol=symbol, qty=qty, avg_buy_price=buy_price), 201

    @app.delete("/api/portfolio/<symbol>")
    def api_holding_remove(symbol):
        store.holding_remove(symbol.upper(), user_id=current_user_id())
        return jsonify(symbol=symbol.upper(), removed=True)

    # -- API: price alerts -----------------------------------------------------
    def enriched_alerts():
        evaluate_alerts_now()
        return [enrich_alert(a, market.get(a["symbol"]))
                for a in store.alerts(user_id=current_user_id())]

    def owned_alert(alert_id):
        alert = store.alert(alert_id)
        if alert is None or alert["user_id"] != current_user_id():
            return None
        return alert

    @app.get("/api/alerts")
    def api_alerts():
        return jsonify(enriched_alerts())

    @app.post("/api/alerts")
    @plan_limit("alerts")
    def api_alert_add():
        data = request.get_json(silent=True) or {}
        symbol = str(data.get("symbol", "")).upper()
        condition = str(data.get("condition", "")).lower()
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        if condition not in CONDITIONS:
            return jsonify(error=f"condition must be one of {list(CONDITIONS)}"), 400
        note = str(data.get("note", ""))[:200]
        if condition == "trailing":
            try:
                trailing_pct = float(data["trailing_pct"])
            except (KeyError, TypeError, ValueError):
                return jsonify(error="trailing_pct (number) is required for trailing alerts"), 400
            if not 0 < trailing_pct < 90:
                return jsonify(error="trailing_pct must be between 0 and 90"), 400
            current = market.get(symbol)["price"]
            alert = store.alert_add(symbol, condition, current, note,
                                    user_id=current_user_id(),
                                    trailing_pct=trailing_pct, peak_price=current)
        else:
            try:
                target = float(data["target_price"])
            except (KeyError, TypeError, ValueError):
                return jsonify(error="target_price (number) is required"), 400
            if target <= 0:
                return jsonify(error="target_price must be positive"), 400
            alert = store.alert_add(symbol, condition, target, note,
                                    user_id=current_user_id())
        audit("alert_created", f"{symbol} {condition}", target=str(alert["id"]),
              after=alert)
        evaluate_alerts_now()  # fires immediately if the condition already holds
        return jsonify(enrich_alert(store.alert(alert["id"]),
                                    market.get(symbol))), 201

    @app.patch("/api/alerts/<int:alert_id>")
    def api_alert_patch(alert_id):
        if owned_alert(alert_id) is None:
            return jsonify(error="Unknown alert"), 404
        data = request.get_json(silent=True) or {}
        if not isinstance(data.get("active"), bool):
            return jsonify(error="active (boolean) is required"), 400
        if data["active"]:
            store.alert_reactivate(alert_id)
            _a = store.alert(alert_id)
            if _a and _a["condition"] == "trailing":
                _q = market.get(_a["symbol"])
                if _q:
                    store.alert_update_peak(alert_id, _q["price"])  # reset peak
            evaluate_alerts_now()
        else:
            store.alert_deactivate(alert_id)
        alert = store.alert(alert_id)
        audit("alert_updated", f"active={data['active']}",
              target=str(alert_id), after=alert)
        return jsonify(enrich_alert(alert, market.get(alert["symbol"])))

    @app.delete("/api/alerts/<int:alert_id>")
    def api_alert_remove(alert_id):
        existing = owned_alert(alert_id)
        if existing is None:
            return jsonify(error="Unknown alert"), 404
        store.alert_remove(alert_id)
        audit("alert_deleted", target=str(alert_id), before=existing)
        return jsonify(id=alert_id, removed=True)

    # -- API: fundamentals -------------------------------------------------------
    def fundamentals_payload(symbol):
        row = fund_data.get(symbol) or {}
        quote = market.get(symbol)
        upside = None
        if row.get("target_mean") and quote and quote["price"]:
            upside = round((row["target_mean"] / quote["price"] - 1) * 100, 2)
        return {
            "symbol": symbol,
            "market_cap": row.get("market_cap"),
            "pe_ratio": row.get("pe_ratio"),
            "dividend_yield": row.get("dividend_yield"),
            "target_mean": row.get("target_mean"),
            "target_high": row.get("target_high"),
            "target_low": row.get("target_low"),
            "recommendation_mean": row.get("recommendation_mean"),
            "analyst_count": row.get("analyst_count"),
            "return_on_equity_pct": row.get("return_on_equity_pct"),
            "debt_to_equity": row.get("debt_to_equity"),
            "revenue_growth_pct": row.get("revenue_growth_pct"),
            "profit_growth_pct": row.get("profit_growth_pct"),
            "gross_margin_pct": row.get("gross_margin_pct"),
            "operating_margin_pct": row.get("operating_margin_pct"),
            "profit_margin_pct": row.get("profit_margin_pct"),
            "industry": row.get("industry"),
            "target_upside_pct": upside,
            "pe_percentile": fundamentals_cache.pe_percentile(symbol, row.get("pe_ratio")),
            "fetched_at": row.get("fetched_at"),
            "cached": bool(row),
        }

    @app.get("/api/stocks/<symbol>/fundamentals")
    def api_fundamentals(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(fundamentals_payload(symbol.upper()))

    @app.get("/api/stocks/<symbol>/financials")
    def api_financials(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        if not fundamentals_cache.financials(sym):
            payload = refresh_financials(sym)
        else:
            rows = fundamentals_cache.financials(sym)
            payload = {"financials": rows,
                       "shareholding": fundamentals_cache.shareholding(sym),
                       "ratios": latest_statement_ratios(rows)}
        return jsonify(symbol=sym, **payload)

    @app.post("/api/stocks/<symbol>/financials/refresh")
    def api_financials_refresh(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(symbol=sym, **refresh_financials(sym))

    @app.get("/api/stocks/<symbol>/corporate-actions")
    def api_corp_actions(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        payload = fundamentals_cache.corp_actions(sym)
        if payload is None:
            payload = refresh_corp_actions(sym)
        return jsonify(symbol=sym, **payload)

    @app.post("/api/stocks/<symbol>/corporate-actions/refresh")
    def api_corp_actions_refresh(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(symbol=sym, **refresh_corp_actions(sym))

    @app.get("/api/stocks/<symbol>/quarterly")
    def api_quarterly(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        if not fundamentals_cache.quarterly_financials(sym):
            payload = refresh_quarterly(sym)
        else:
            payload = {"quarterly": fundamentals_cache.quarterly_financials(sym)}
        return jsonify(symbol=sym, **payload)

    @app.post("/api/stocks/<symbol>/quarterly/refresh")
    def api_quarterly_refresh(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(symbol=sym, **refresh_quarterly(sym))

    @app.get("/api/stocks/<symbol>/insider")
    def api_insider(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        payload = fundamentals_cache.insider(sym)
        if payload is None:
            payload = refresh_insider(sym)
        return jsonify(symbol=sym, **payload)

    @app.post("/api/stocks/<symbol>/insider/refresh")
    def api_insider_refresh(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(symbol=sym, **refresh_insider(symbol))

    @app.get("/api/stocks/<symbol>/holders")
    def api_holders(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        payload = fundamentals_cache.holders(sym)
        if payload is None:
            payload = refresh_holders(symbol)
        return jsonify(symbol=sym, **payload)

    @app.post("/api/stocks/<symbol>/holders/refresh")
    def api_holders_refresh(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(symbol=sym, **refresh_holders(symbol))

    _flows_cache = {"at": 0.0, "data": []}

    @app.get("/api/market-flows")
    def api_market_flows():
        try:
            days = int(request.args.get("days", 30))
        except (TypeError, ValueError):
            return jsonify(error="days must be a number"), 400
        if not 1 <= days <= 90:
            return jsonify(error="days must be between 1 and 90"), 400
        now = time.time()
        if now - _flows_cache["at"] > 300:
            fetcher = flows_fetcher or _fetch_fii_dii_yahoo
            try:
                _flows_cache["data"] = fetcher(days=90) or []
            except Exception:
                _flows_cache["data"] = []
            _flows_cache["at"] = now
        rows = _flows_cache["data"][-days:]
        fii = round(sum(r["fii_net"] for r in rows if r.get("fii_net") is not None), 2)
        dii = round(sum(r["dii_net"] for r in rows if r.get("dii_net") is not None), 2)
        return jsonify(days=days, flows=rows, fii_net_total=fii, dii_net_total=dii)

    @app.post("/api/stocks/<symbol>/fundamentals/refresh")
    def api_fundamentals_refresh(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        if refresh_fundamentals(symbol.upper()) is None:
            return jsonify(error="Fundamentals unavailable from provider"), 502
        return jsonify(fundamentals_payload(symbol.upper()))

    @app.post("/api/fundamentals/refresh")
    def api_fundamentals_refresh_bulk():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        fetcher = fundamentals_fetcher or _fetch_fundamentals_yahoo
        quotes = market.list_all(market=market_filter)
        data = fetcher({q["symbol"]: q["currency"] for q in quotes}) or {}
        sup = _supplement_for({q["symbol"]: q["currency"] for q in quotes})
        updated = 0
        for sym, row in data.items():
            fund_data[sym.upper()] = fundamentals_cache.save(
                sym, _merge_supplement(row, sup.get(sym.upper())))
            updated += 1
        return jsonify(market=market_filter, updated=updated, symbols=len(quotes))

    def earnings_payload(symbol):
        row, days = earnings_days(symbol)
        row = row or {}
        since = None
        if row.get("last_earnings_date"):
            try:
                since = (datetime.now().date()
                         - datetime.strptime(row["last_earnings_date"], "%Y-%m-%d").date()).days
            except ValueError:
                since = None
        return {
            "symbol": symbol,
            "next_earnings_date": row.get("next_earnings_date"),
            "eps_estimate": row.get("eps_estimate"),
            "days_to": days,
            "last_earnings_date": row.get("last_earnings_date"),
            "last_surprise_pct": row.get("last_surprise_pct"),
            "avg_abs_surprise_pct": row.get("avg_abs_surprise_pct"),
            "days_since": since,
            "fetched_at": row.get("fetched_at"),
            "cached": bool(row),
        }

    @app.get("/api/stocks/<symbol>/earnings")
    def api_earnings(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(earnings_payload(symbol.upper()))

    @app.post("/api/stocks/<symbol>/earnings/refresh")
    def api_earnings_refresh(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        if refresh_earnings(symbol.upper()) is None:
            return jsonify(error="Earnings data unavailable from provider"), 502
        return jsonify(earnings_payload(symbol.upper()))

    @app.post("/api/earnings/refresh")
    def api_earnings_refresh_bulk():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        fetcher = earnings_fetcher or _fetch_earnings_yahoo
        quotes = market.list_all(market=market_filter)
        data = fetcher({q["symbol"]: q["currency"] for q in quotes}) or {}
        updated = 0
        for sym, row in data.items():
            earnings_data[sym.upper()] = fundamentals_cache.save_earnings(sym, row)
            updated += 1
        return jsonify(market=market_filter, updated=updated, symbols=len(quotes))

    # -- API: dividends -------------------------------------------------------------
    def dividend_payload(symbol):
        row = dividends_data.get(symbol) or {}
        days = None
        if row.get("ex_date"):
            try:
                days = (datetime.strptime(row["ex_date"], "%Y-%m-%d").date()
                        - datetime.now().date()).days
            except ValueError:
                days = None
        return {"symbol": symbol, "ex_date": row.get("ex_date"),
                "payment_date": row.get("payment_date"),
                "dividend_rate": row.get("dividend_rate"),
                "days_to_ex": days, "fetched_at": row.get("fetched_at"),
                "cached": bool(row)}

    @app.get("/api/stocks/<symbol>/dividend")
    def api_dividend(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(dividend_payload(symbol.upper()))

    @app.post("/api/stocks/<symbol>/dividend/refresh")
    def api_dividend_refresh(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        if refresh_dividend(symbol.upper()) is None:
            return jsonify(error="Dividend data unavailable from provider"), 502
        return jsonify(dividend_payload(symbol.upper()))

    @app.post("/api/dividends/refresh")
    def api_dividends_refresh_bulk():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        fetcher = dividends_fetcher or _fetch_dividends_yahoo
        quotes = market.list_all(market=market_filter)
        data = fetcher({q["symbol"]: q["currency"] for q in quotes}) or {}
        updated = 0
        for sym, row in data.items():
            dividends_data[sym.upper()] = fundamentals_cache.save_dividend(sym, row)
            updated += 1
        return jsonify(market=market_filter, updated=updated, symbols=len(quotes))

    @app.get("/api/dividends/upcoming")
    def api_dividends_upcoming():
        try:
            days = int(request.args.get("days", 90))
        except ValueError:
            return jsonify(error="days must be a number"), 400
        if days < 0:
            return jsonify(error="days must be >= 0"), 400
        rows = []
        for sym, row in dividends_data.items():
            p = dividend_payload(sym)
            if p["days_to_ex"] is not None and 0 <= p["days_to_ex"] <= days:
                q = market.get(sym)
                rows.append({**p, "name": q["name"] if q else "",
                             "country": q["country"] if q else "",
                             "currency": q["currency"] if q else ""})
        rows.sort(key=lambda r: r["days_to_ex"])
        return jsonify(days=days, upcoming=rows)

    @app.get("/dividends")
    def dividends_page():
        return render_template("dividends.html")

    @app.get("/earnings-calendar")
    def earnings_calendar_page():
        return render_template("earnings_calendar.html")

    @app.get("/indices/options")
    def index_options_page():
        return render_template("index_options.html",
                               selected=request.args.get("name", "NIFTY").upper())

    @app.get("/layouts")
    def layouts_page():
        return render_template("layouts.html")

    # -- API: screener ---------------------------------------------------------
    _warm_state = {"running": False, "done": 0, "total": 0,
                   "started_at": None, "finished_at": None, "market": "ALL"}

    def _warm_handler(payload, progress):
        mf = (payload or {}).get("market", "ALL")
        symbols = [q["symbol"] for q in market.list_all(market=mf)]
        _warm_state.update(running=True, done=0, total=len(symbols),
                           started_at=datetime.now().isoformat(timespec="seconds"),
                           finished_at=None, market=mf)
        try:
            for i, sym in enumerate(symbols):
                try:
                    get_prediction(sym)
                except Exception:
                    pass
                _warm_state["done"] = i + 1
                progress(i + 1, len(symbols))
        finally:
            _warm_state["running"] = False
            _warm_state["finished_at"] = datetime.now().isoformat(timespec="seconds")
        return {"warmed": len(symbols), "market": mf}

    job_queue.register("warm_forecasts", _warm_handler)

    def screener_digest_scorer(market_filter, filters=[], top_n=10):
        """Score symbols with the same forecast inputs the screener uses.

        Keeps the digest deterministic: ranked by predicted change (desc),
        ties broken by symbol; only the digest columns are emitted.
        """
        filters = filters if isinstance(filters, dict) else {}
        try:
            horizon = int(filters.get("horizon", 30) or 30)
        except (TypeError, ValueError):
            horizon = 30
        if horizon not in HORIZONS:
            horizon = 30
        signal = str(filters.get("signal") or "any").lower()
        sector = str(filters.get("sector") or "any").lower()
        min_change = filters.get("min_change_pct")
        try:
            min_change = None if min_change in (None, "") else float(min_change)
        except (TypeError, ValueError):
            min_change = None
        rows = []
        for quote in market.list_all(market=market_filter):
            if sector != "any" and str(quote.get("sector", "")).lower() != sector:
                continue
            try:
                p = get_prediction(quote["symbol"])
            except Exception:
                continue
            pred = next((x for x in (p.get("predictions") or [])
                         if x.get("horizon_days") == horizon), None)
            if pred is None:
                continue
            sig = (p.get("signals") or {}).get(str(horizon))
            if signal != "any" and str(sig or "").lower() != signal:
                continue
            change_pct = pred.get("change_pct")
            if min_change is not None and (change_pct is None
                                           or change_pct < min_change):
                continue
            rows.append({
                "symbol": quote.get("symbol", ""),
                "name": quote.get("name", ""),
                "market": quote.get("market", ""),
                "price": quote.get("price", 0.0),
                "change_pct": change_pct if change_pct is not None else 0.0,
                "score": round(float(change_pct or 0.0), 4),
                "signal": sig,
                "confidence": p.get("confidence"),
            })
        rows.sort(key=lambda r: (-float(r.get("score") or 0.0),
                                 str(r.get("symbol") or "")))
        return rows[: int(top_n)]

    job_queue.register(
        "screener_digest",
        lambda payload, progress: run_screener_digest(
            payload, progress, scorer=screener_digest_scorer))

    @app.post("/api/screener/warm")
    def api_screener_warm():
        """Start background forecast precomputation so the first full
        screener run is fast (fills memory + disk prediction caches)."""
        mf = (request.args.get("market") or "ALL").upper()
        if mf not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        if _warm_state["running"]:
            return jsonify(**_warm_state, already_running=True)
        if job_queue._threads:
            job = job_queue.enqueue(current_user_id(), "warm_forecasts",
                                    {"market": mf})
            return jsonify(**_warm_state, started=True, job_id=job["id"])
        _warm_state.update(running=True, done=0,
                           total=len(market.list_all(market=mf)),
                           started_at=datetime.now().isoformat(timespec="seconds"),
                           finished_at=None, market=mf)
        threading.Thread(target=_warm_handler,
                         args=({"market": mf}, lambda d, t: None),
                         daemon=True).start()
        return jsonify(**_warm_state, started=True)

    @app.get("/api/screener/warm/status")
    def api_screener_warm_status():
        return jsonify(**_warm_state)

    @app.post("/api/jobs")
    def api_job_create():
        data = request.get_json(silent=True) or {}
        kind = str(data.get("kind", ""))
        payload = data.get("payload") or {}
        if not isinstance(payload, dict):
            return jsonify(error="payload must be an object"), 400
        try:
            row = job_queue.enqueue(current_user_id(), kind, payload)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(row), 201

    @app.get("/api/jobs")
    def api_jobs():
        return jsonify(store.jobs(current_user_id()))

    @app.get("/api/jobs/<int:jid>")
    def api_job_get(jid):
        row = store.job(jid)
        if row is None or row["user_id"] != current_user_id():
            return jsonify(error="Unknown job"), 404
        return jsonify(row)

    @app.get("/api/screener")
    def api_screener():
        if str(request.args.get("fast", "")).lower() in ("1", "true", "on"):
            # Quotes-only screen: no forecasts computed (sub-second even
            # cold over 3k+ symbols). Subset of full-screener params.
            _mf = request.args.get("market", "ALL").upper()
            if _mf not in {"ALL", "US", "IN"}:
                return jsonify(error="market must be ALL, US or IN"), 400
            _sector = request.args.get("sector", "any").lower()
            if _sector != "any" and _sector not in {s.lower() for s in market.sectors()}:
                return jsonify(error=f"sector must be any or one of {market.sectors()}"), 400
            _sort = request.args.get("sort", "change_pct")
            if _sort not in {"change_pct", "change", "price", "name", "symbol", "volume"}:
                return jsonify(error="fast sort must be change_pct, change, price, name, symbol or volume"), 400
            _rows = market.list_all(query=request.args.get("q", ""), sort=_sort,
                                    order=request.args.get("order", "desc"),
                                    market=_mf)
            if _sector != "any":
                _rows = [r for r in _rows if r["sector"].lower() == _sector]
            _fields = ("symbol", "name", "sector", "country", "market",
                       "currency", "price", "change_pct", "change", "volume",
                       "open", "high", "low", "real", "data_source")
            _fast_rows = [{k: r.get(k) for k in _fields} for r in _rows]
            return jsonify(fast=True, market=_mf, count=len(_fast_rows),
                           results=_fast_rows)

        def num(name):
            raw = request.args.get(name)
            if raw in (None, ""):
                return None
            try:
                return float(raw)
            except ValueError:
                raise ValueError(f"{name} must be a number")

        try:
            horizon = int(request.args.get("horizon", 30))
            min_rsi, max_rsi = num("min_rsi"), num("max_rsi")
            min_change, max_change = num("min_change_pct"), num("max_change_pct")
            min_cap, max_cap = num("min_market_cap"), num("max_market_cap")
            min_pe, max_pe = num("min_pe"), num("max_pe")
            earn_within = num("earnings_within_days")
            min_yield = num("min_dividend_yield")
            ex_within = num("ex_dividend_within_days")
            min_upside = num("min_target_upside_pct")
            min_sentiment = num("min_news_sentiment")
            min_ern = num("min_earnings_reaction_pct")
            min_ivp = num("min_iv_percentile")
            min_sur = num("min_last_eps_surprise_pct")
            min_streak = num("min_surprise_streak")
            max_rec = num("max_recommendation_mean")
            min_an = num("min_analysts")
            min_roe = num("min_roe_pct")
            max_debt = num("max_debt_to_equity")
            min_rev = num("min_revenue_growth_pct")
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        market_filter = request.args.get("market", "ALL").upper()
        signal = request.args.get("signal", "any").lower()
        confidence = request.args.get("confidence", "any").lower()
        vol_regime = request.args.get("vol_regime", "any").lower()
        mtf = request.args.get("mtf", "any").lower()
        trend = request.args.get("trend", "any").lower()
        sector = request.args.get("sector", "any").lower()
        relative = request.args.get("relative_signal", "any").lower()
        sort = request.args.get("sort", "change_pct")
        order = request.args.get("order", "desc")
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        if signal not in {"any", "bullish", "bearish", "neutral"}:
            return jsonify(error="signal must be any, Bullish, Bearish or Neutral"), 400
        if confidence not in {"any", "high", "medium", "low"}:
            return jsonify(error="confidence must be any, High, Medium or Low"), 400
        if vol_regime not in {"any", "low", "normal", "elevated", "high"}:
            return jsonify(error="vol_regime must be any, Low, Normal, Elevated or High"), 400
        if mtf not in {"any", "aligned_bullish", "aligned_bearish", "divergent", "mixed"}:
            return jsonify(error="mtf must be any, aligned_bullish, aligned_bearish, divergent or mixed"), 400
        if sector != "any" and sector not in {s.lower() for s in market.sectors()}:
            return jsonify(error=f"sector must be any or one of {market.sectors()}"), 400
        if relative not in {"any", "outperform", "underperform", "neutral", "inconclusive"}:
            return jsonify(error="relative_signal must be any, Outperform, "
                                 "Underperform, Neutral or Inconclusive"), 400
        if sort not in {"change_pct", "price", "rsi_14", "day_change_pct",
                        "market_cap", "pe_ratio", "sector_relative_change_pct",
                        "trend_strength", "target_upside_pct",
                        "pct_from_52w_high", "news_sentiment", "atm_iv_pct",
                        "iv_percentile_pct", "earnings_avg_abs_reaction_pct",
                        "earnings_avg_drift5_pct", "last_eps_surprise_pct",
                        "recommendation_mean", "eps_surprise_streak",
                        "days_to_earnings", "days_to_ex_dividend",
                        "dividend_yield", "pe_percentile", "beta_vs_country",
                        "volatility_percentile", "analyst_count",
                        "mtf_score", "volatility_30d_annualized_pct",
                        "return_on_equity_pct", "debt_to_equity",
                        "revenue_growth_pct", "target_revision_pct"}:
            return jsonify(error="sort must be change_pct, price, rsi_14, "
                                 "day_change_pct, market_cap, pe_ratio, "
                                 "sector_relative_change_pct, trend_strength, "
                                 "target_upside_pct, pct_from_52w_high, "
                                 "news_sentiment, atm_iv_pct, iv_percentile_pct, "
                                 "earnings_avg_abs_reaction_pct, "
                                 "earnings_avg_drift5_pct, last_eps_surprise_pct, "
                                 "recommendation_mean, eps_surprise_streak, "
                                 "days_to_earnings, days_to_ex_dividend, "
                                 "dividend_yield, pe_percentile, beta_vs_country, "
                                 "volatility_percentile, analyst_count, mtf_score, "
                                 "volatility_30d_annualized_pct, return_on_equity_pct, "
                                 "debt_to_equity, revenue_growth_pct or "
                                 "target_revision_pct"), 400
        if min_rsi is not None and not 0 <= min_rsi <= 100:
            return jsonify(error="min_rsi must be between 0 and 100"), 400
        if max_rsi is not None and not 0 <= max_rsi <= 100:
            return jsonify(error="max_rsi must be between 0 and 100"), 400
        if min_rsi is not None and max_rsi is not None and min_rsi > max_rsi:
            return jsonify(error="min_rsi must not exceed max_rsi"), 400
        if min_change is not None and max_change is not None and min_change > max_change:
            return jsonify(error="min_change_pct must not exceed max_change_pct"), 400
        if min_cap is not None and max_cap is not None and min_cap > max_cap:
            return jsonify(error="min_market_cap must not exceed max_market_cap"), 400
        if min_pe is not None and max_pe is not None and min_pe > max_pe:
            return jsonify(error="min_pe must not exceed max_pe"), 400
        if earn_within is not None and earn_within < 0:
            return jsonify(error="earnings_within_days must be >= 0"), 400
        if min_yield is not None and min_yield < 0:
            return jsonify(error="min_dividend_yield must be >= 0"), 400
        if ex_within is not None and ex_within < 0:
            return jsonify(error="ex_dividend_within_days must be >= 0"), 400
        if min_sentiment is not None and not -1 <= min_sentiment <= 1:
            return jsonify(error="min_news_sentiment must be between -1 and 1"), 400
        if min_ern is not None and not 0 <= min_ern <= 100:
            return jsonify(error="min_earnings_reaction_pct must be between 0 and 100"), 400
        if min_ivp is not None and not 0 <= min_ivp <= 100:
            return jsonify(error="min_iv_percentile must be between 0 and 100"), 400
        if min_sur is not None and not -100 <= min_sur <= 100:
            return jsonify(error="min_last_eps_surprise_pct must be between -100 and 100"), 400
        if min_streak is not None and not -20 <= min_streak <= 20:
            return jsonify(error="min_surprise_streak must be between -20 and 20"), 400
        if max_rec is not None and not 1 <= max_rec <= 5:
            return jsonify(error="max_recommendation_mean must be between 1 and 5"), 400
        if min_an is not None and min_an < 0:
            return jsonify(error="min_analysts must be >= 0"), 400
        if min_roe is not None and not -200 <= min_roe <= 500:
            return jsonify(error="min_roe_pct must be between -200 and 500"), 400
        if max_debt is not None and not -100 <= max_debt <= 100000:
            return jsonify(error="max_debt_to_equity must be between -100 and 100000"), 400
        if min_rev is not None and not -200 <= min_rev <= 1000:
            return jsonify(error="min_revenue_growth_pct must be between -200 and 1000"), 400

        rows = []
        for quote in market.list_all(market=market_filter):
            # Cheap pre-filters (quote/fundamentals/caches only) run BEFORE
            # the expensive prediction compute; the detailed checks below
            # re-verify identically. Keeps filtered screens over the
            # expanded universe fast on a cold process.
            if sector != "any" and quote["sector"].lower() != sector:
                continue
            _pf = fund_data.get(quote["symbol"]) or {}
            if min_cap is not None and (_pf.get("market_cap") is None or _pf["market_cap"] < min_cap):
                continue
            if max_cap is not None and (_pf.get("market_cap") is None or _pf["market_cap"] > max_cap):
                continue
            if min_pe is not None and (_pf.get("pe_ratio") is None or _pf["pe_ratio"] < min_pe):
                continue
            if max_pe is not None and (_pf.get("pe_ratio") is None or _pf["pe_ratio"] > max_pe):
                continue
            if max_rec is not None and (_pf.get("recommendation_mean") is None
                                        or _pf["recommendation_mean"] > max_rec):
                continue
            if min_an is not None and ((_pf.get("analyst_count") or 0) < min_an):
                continue
            if min_roe is not None and (_pf.get("return_on_equity_pct") is None
                                        or _pf["return_on_equity_pct"] < min_roe):
                continue
            if max_debt is not None and (_pf.get("debt_to_equity") is None
                                         or _pf["debt_to_equity"] > max_debt):
                continue
            if min_rev is not None and (_pf.get("revenue_growth_pct") is None
                                        or _pf["revenue_growth_pct"] < min_rev):
                continue
            if min_yield is not None and (_pf.get("dividend_yield") is None
                                          or _pf["dividend_yield"] < min_yield):
                continue
            if min_upside is not None:
                _up = (round((_pf["target_mean"] / quote["price"] - 1) * 100, 2)
                       if _pf.get("target_mean") and quote["price"] else None)
                if _up is None or _up < min_upside:
                    continue
            if earn_within is not None or min_sur is not None:
                _er, _ed = earnings_days(quote["symbol"])
                if earn_within is not None and (_ed is None or _ed > earn_within):
                    continue
                if min_sur is not None and ((_er or {}).get("last_surprise_pct") is None
                                            or (_er or {}).get("last_surprise_pct") < min_sur):
                    continue
            if ex_within is not None:
                _dr = dividends_data.get(quote["symbol"]) or {}
                _dd = None
                if _dr.get("ex_date"):
                    try:
                        _dd = (datetime.strptime(_dr["ex_date"], "%Y-%m-%d").date()
                               - datetime.now().date()).days
                    except ValueError:
                        _dd = None
                if _dd is None or _dd < 0 or _dd > ex_within:
                    continue
            if min_sentiment is not None:
                _items = (news_data.get(quote["symbol"]) or {}).get("items") or []
                _sents = [i["sentiment"] for i in _items if i.get("sentiment") is not None]
                _ns = round(sum(_sents) / len(_sents), 2) if _sents else None
                if _ns is None or _ns < min_sentiment:
                    continue
            if min_ern is not None:
                _hd = earnings_histories_data.get(quote["symbol"])
                _ea = (earnings_event_stats(earnings_events(
                    market, quote["symbol"], _hd))["avg_abs_reaction_pct"] if _hd else None)
                if _ea is None or _ea < min_ern:
                    continue
            if min_streak is not None:
                if surprise_streak(fundamentals_cache.earnings_surprises(quote["symbol"])) < min_streak:
                    continue
            if min_ivp is not None:
                _oi_pre = options_data.get(quote["symbol"]) or {}
                _ivp_pre = None
                if _oi_pre.get("atm_iv_pct") is not None:
                    try:
                        _st_pre = iv_stats(fundamentals_cache.iv_history(quote["symbol"]))
                        if _st_pre["count"] >= 5:
                            _ivp_pre = _st_pre["iv_percentile_pct"]
                    except Exception:
                        _ivp_pre = None
                if _ivp_pre is None or _ivp_pre < min_ivp:
                    continue
            try:
                p = get_prediction(quote["symbol"])
            except ValueError:
                continue
            e = next(x for x in p["predictions"] if x["horizon_days"] == horizon)
            ind = p["indicators"]
            row_signal = p["signals"][str(horizon)]
            if signal != "any" and row_signal.lower() != signal:
                continue
            if confidence != "any" and p["confidence"].lower() != confidence:
                continue
            if vol_regime != "any" and ind["volatility_regime"].lower() != vol_regime:
                continue
            _mtf = p.get("multi_timeframe") or {}
            if mtf != "any" and (_mtf.get("alignment") or "").lower().replace(" ", "_") != mtf:
                continue
            if trend != "any" and ind["trend"].lower() != trend:
                continue
            if sector != "any" and quote["sector"].lower() != sector:
                continue
            rel = ((p.get("sector_relative") or {}).get("by_horizon") or {}).get(str(horizon))
            if relative != "any" and (rel is None or rel["signal"].lower() != relative):
                continue
            if min_rsi is not None and ind["rsi_14"] < min_rsi:
                continue
            if max_rsi is not None and ind["rsi_14"] > max_rsi:
                continue
            if min_change is not None and e["change_pct"] < min_change:
                continue
            if max_change is not None and e["change_pct"] > max_change:
                continue
            fund = fund_data.get(quote["symbol"]) or {}
            if min_cap is not None and (fund.get("market_cap") is None
                                        or fund["market_cap"] < min_cap):
                continue
            if max_cap is not None and (fund.get("market_cap") is None
                                        or fund["market_cap"] > max_cap):
                continue
            if min_pe is not None and (fund.get("pe_ratio") is None
                                       or fund["pe_ratio"] < min_pe):
                continue
            if max_pe is not None and (fund.get("pe_ratio") is None
                                       or fund["pe_ratio"] > max_pe):
                continue
            if max_rec is not None and (fund.get("recommendation_mean") is None
                                        or fund["recommendation_mean"] > max_rec):
                continue
            if min_an is not None and ((fund.get("analyst_count") or 0) < min_an):
                continue
            if min_roe is not None and (fund.get("return_on_equity_pct") is None
                                        or fund["return_on_equity_pct"] < min_roe):
                continue
            if max_debt is not None and (fund.get("debt_to_equity") is None
                                         or fund["debt_to_equity"] > max_debt):
                continue
            if min_rev is not None and (fund.get("revenue_growth_pct") is None
                                        or fund["revenue_growth_pct"] < min_rev):
                continue
            earn_row, earn_days = earnings_days(quote["symbol"])
            if earn_within is not None and (earn_days is None or earn_days > earn_within):
                continue
            if min_sur is not None and ((earn_row or {}).get("last_surprise_pct") is None
                                        or (earn_row or {}).get("last_surprise_pct") < min_sur):
                continue
            if min_yield is not None and (fund.get("dividend_yield") is None
                                          or fund["dividend_yield"] < min_yield):
                continue
            div_row = dividends_data.get(quote["symbol"]) or {}
            div_days = None
            if div_row.get("ex_date"):
                try:
                    div_days = (datetime.strptime(div_row["ex_date"], "%Y-%m-%d").date()
                                - datetime.now().date()).days
                except ValueError:
                    div_days = None
            if ex_within is not None and (div_days is None or div_days < 0
                                           or div_days > ex_within):
                continue
            upside = None
            if fund.get("target_mean") and quote["price"]:
                upside = round((fund["target_mean"] / quote["price"] - 1) * 100, 2)
            if min_upside is not None and (upside is None or upside < min_upside):
                continue
            _news_items = (news_data.get(quote["symbol"]) or {}).get("items") or []
            _sentiments = [i["sentiment"] for i in _news_items
                           if i.get("sentiment") is not None]
            news_sentiment = round(sum(_sentiments) / len(_sentiments), 2) if _sentiments else None
            if min_sentiment is not None and (news_sentiment is None
                                              or news_sentiment < min_sentiment):
                continue
            _streak = surprise_streak(
                fundamentals_cache.earnings_surprises(quote["symbol"]))
            _hist_dates = earnings_histories_data.get(quote["symbol"])
            _earn_stats = (earnings_event_stats(earnings_events(
                market, quote["symbol"], _hist_dates)) if _hist_dates else None)
            _earn_abs = _earn_stats["avg_abs_reaction_pct"] if _earn_stats else None
            _earn_drift = _earn_stats["avg_drift5_pct"] if _earn_stats else None
            if min_ern is not None and (_earn_abs is None or _earn_abs < min_ern):
                continue
            _oi_row = options_data.get(quote["symbol"]) or {}
            _iv_pctile = None
            if _oi_row.get("atm_iv_pct") is not None:
                try:
                    _st = iv_stats(fundamentals_cache.iv_history(quote["symbol"]))
                    if _st["count"] >= 5:
                        _iv_pctile = _st["iv_percentile_pct"]
                except Exception:
                    pass
            if min_ivp is not None and (_iv_pctile is None or _iv_pctile < min_ivp):
                continue
            if min_streak is not None and _streak < min_streak:
                continue
            rows.append({
                "symbol": quote["symbol"], "name": quote["name"],
                "sector": quote["sector"],
                "country": quote["country"], "market": quote["market"],
                "currency": quote["currency"], "price": quote["price"],
                "day_change_pct": quote["change_pct"],
                "predicted_price": e["predicted_price"],
                "change_pct": e["change_pct"],
                "low": e["low"], "high": e["high"],
                "signal": row_signal, "confidence": p["confidence"],
                "rsi_14": ind["rsi_14"], "trend": ind["trend"],
                "sma_50": ind["sma_50"], "sma_200": ind["sma_200"],
                "volatility_30d_annualized_pct": ind["volatility_30d_annualized_pct"],
                "volatility_regime": ind["volatility_regime"],
                "volatility_percentile": ind["volatility_percentile"],
                "trend_strength": ind["trend_strength"],
                "trend_strength_label": ind["trend_strength_label"],
                "high_52w": ind["high_52w"], "low_52w": ind["low_52w"],
                "pct_from_52w_high": ind["pct_from_52w_high"],
                "beta_vs_country": (p.get("beta_vs_country") or {}).get("beta"),
                "mtf_alignment": (p.get("multi_timeframe") or {}).get("alignment"),
                "mtf_score": (p.get("multi_timeframe") or {}).get("score"),
                "news_sentiment": news_sentiment,
                "atm_iv_pct": _oi_row.get("atm_iv_pct"),
                "iv_percentile_pct": _iv_pctile,
                "earnings_avg_abs_reaction_pct": _earn_abs,
                "earnings_avg_drift5_pct": _earn_drift,
                "eps_surprise_streak": _streak,
                "market_cap": fund.get("market_cap"),
                "pe_ratio": fund.get("pe_ratio"),
                "dividend_yield": fund.get("dividend_yield"),
                "return_on_equity_pct": fund.get("return_on_equity_pct"),
                "debt_to_equity": fund.get("debt_to_equity"),
                "revenue_growth_pct": fund.get("revenue_growth_pct"),
                "profit_growth_pct": fund.get("profit_growth_pct"),
                "gross_margin_pct": fund.get("gross_margin_pct"),
                "operating_margin_pct": fund.get("operating_margin_pct"),
                "profit_margin_pct": fund.get("profit_margin_pct"),
                "industry": fund.get("industry"),
                "sector_relative_change_pct": rel["relative_change_pct"] if rel else None,
                "sector_relative_signal": rel["signal"] if rel else None,
                "next_earnings_date": (earn_row or {}).get("next_earnings_date"),
                "last_eps_surprise_pct": (earn_row or {}).get("last_surprise_pct"),
                "days_to_earnings": earn_days,
                "dividend_rate": div_row.get("dividend_rate"),
                "ex_dividend_date": div_row.get("ex_date"),
                "days_to_ex_dividend": div_days,
                "target_mean": fund.get("target_mean"),
                "recommendation_mean": fund.get("recommendation_mean"),
                "analyst_count": fund.get("analyst_count"),
                "target_upside_pct": upside,
                "pe_percentile": fundamentals_cache.pe_percentile(
                    quote["symbol"], fund.get("pe_ratio")),
                "target_revision_pct": target_revision_pct(
                    fundamentals_cache.history_series(quote["symbol"], "target_mean")),
                "data_source": quote["data_source"], "real": quote["real"],
            })
        _dsl_raw = request.args.get("dsl", "")
        if _dsl_raw:
            try:
                _dsl_ast = parse_screener_dsl(_dsl_raw)
            except ValueError as exc:
                return jsonify(error=f"Invalid dsl: {exc}"), 400
            rows = [r for r in rows if eval_screener_dsl(_dsl_ast, r)]
        if sort in {"market_cap", "pe_ratio", "sector_relative_change_pct",
                    "target_upside_pct", "news_sentiment", "atm_iv_pct",
                    "iv_percentile_pct",
                    "earnings_avg_abs_reaction_pct",
                    "earnings_avg_drift5_pct",
                    "last_eps_surprise_pct",
                    "recommendation_mean",
                    "days_to_earnings",
                    "days_to_ex_dividend",
                    "dividend_yield",
                    "pe_percentile", "beta_vs_country",
                    "volatility_percentile", "analyst_count",
                    "mtf_score", "volatility_30d_annualized_pct",
                    "return_on_equity_pct", "debt_to_equity",
                    "revenue_growth_pct", "target_revision_pct"}:  # unknowns last
            known = [r for r in rows if r[sort] is not None]
            known.sort(key=lambda r: r[sort], reverse=(order != "asc"))
            rows = known + [r for r in rows if r[sort] is None]
        else:
            rows.sort(key=lambda r: r[sort], reverse=(order != "asc"))
        if request.args.get("format") == "csv":
            fields = list(rows[0].keys()) if rows else [
                "symbol", "name", "sector", "market", "price", "change_pct",
                "signal", "confidence", "rsi_14"]
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            return Response(buf.getvalue(), mimetype="text/csv", headers={
                "Content-Disposition": "attachment; filename=screener.csv"})
        return jsonify(horizon_days=horizon, market=market_filter,
                       count=len(rows), results=rows)

    # -- API: forecast accuracy tracking ----------------------------------------
    def accuracy_result():
        """(payload, error_response) — shared by the JSON and CSV endpoints."""
        market_filter = request.args.get("market", "ALL").upper()
        source = request.args.get("source", "any").lower()
        if market_filter not in {"ALL", "US", "IN"}:
            return None, (jsonify(error="market must be ALL, US or IN"), 400)
        if source not in {"any", "live", "backfill"}:
            return None, (jsonify(error="source must be any, live or backfill"), 400)
        horizon = request.args.get("horizon")
        if horizon not in (None, ""):
            try:
                horizon = int(horizon)
            except ValueError:
                horizon = None
            if horizon not in HORIZONS:
                return None, (jsonify(
                    error=f"horizon must be one of {list(HORIZONS)}"), 400)
        uid = current_user_id()
        if store.prediction_log_count(user_id=uid) == 0:
            backfill_predictions(market, store)  # seed history on first use
        rows = store.prediction_log(user_id=uid)
        symbols = {r["symbol"] for r in rows}
        meta = {s: market.get(s) for s in symbols}
        if market_filter != "ALL":
            rows = [r for r in rows
                    if (meta.get(r["symbol"]) or {}).get("country") == market_filter]
        if source != "any":
            rows = [r for r in rows if r["source"] == source]
        if horizon:
            rows = [r for r in rows if r["horizon_days"] == horizon]
        dated = {s: market.dated_closes(s) for s in symbols}
        result = evaluate_log(rows, dated, meta)
        return {"market": market_filter, "source": source,
                "horizon_days": horizon, **result}, None

    @app.get("/api/prediction-accuracy")
    def api_prediction_accuracy():
        payload, err = accuracy_result()
        return err or jsonify(payload)

    _model_acc_cache = {}

    def cached_model_accuracy(market_filter):
        hit = _model_acc_cache.get(market_filter)
        if hit and hit[0] > time.time():
            return hit[1]
        symbols = [q["symbol"] for q in market.list_all(market=market_filter)]
        payload = {"market": market_filter,
                   **model_accuracy(market, symbols)}
        _model_acc_cache[market_filter] = (time.time() + 300, payload)
        return payload

    @app.get("/api/stocks/<symbol>/model-accuracy")
    def api_symbol_model_accuracy(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(symbol=sym, **model_accuracy(market, [sym]))

    @app.get("/api/stocks/<symbol>/interval-calibration")
    def api_symbol_interval_calibration(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(symbol=sym, **interval_calibration(market, [sym]))

    @app.get("/api/model-accuracy")
    def api_model_accuracy():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        return jsonify(cached_model_accuracy(market_filter))

    _rel_acc_cache = {}

    def cached_relative_accuracy(market_filter):
        hit = _rel_acc_cache.get(market_filter)
        if hit and hit[0] > time.time():
            return hit[1]
        symbols = [q["symbol"] for q in market.list_all(market=market_filter)]
        payload = {"market": market_filter,
                   **relative_accuracy(market, symbols)}
        _rel_acc_cache[market_filter] = (time.time() + 3600, payload)
        return payload

    _rel_state = {"running": False, "at": 0.0}
    app.config["REL_ACC_CACHE"] = _rel_acc_cache

    def maybe_precompute_relative(force=False, threaded=False):
        """Warm the relative-accuracy caches (US+IN) off the request path;
        the background tick calls this threaded, tests can call it sync."""
        if _rel_state["running"]:
            return False
        now = time.time()
        if not force and now - _rel_state["at"] < 3600:
            return False
        fresh = (not force) and all(
            (_rel_acc_cache.get(c) or (0,))[0] > now for c in ("US", "IN"))
        if fresh:
            return False

        def work():
            try:
                cached_relative_accuracy("US")
                cached_relative_accuracy("IN")
                cached_earnings_coverage("ALL")
                cached_indices()
            except Exception:
                pass
            finally:
                _rel_state["running"] = False
                _rel_state["at"] = time.time()  # throttle from completion

        if threaded:
            _rel_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    app.config["PRECOMPUTE_RELATIVE"] = maybe_precompute_relative
    app.config["CHECK_SIGNAL_FLIPS"] = maybe_check_signal_flips
    app.config["CHECK_FUNDAMENTAL_ALERTS"] = maybe_check_fundamental_alerts
    app.config["CHECK_FORMULA_ALERTS"] = maybe_check_formula_alerts
    app.config["DAILY_DIGEST"] = maybe_daily_digest
    app.config["DAILY_BACKUP"] = maybe_daily_backup
    app.config["CHECK_TARGET_ALERTS"] = maybe_check_target_alerts

    _earn_cov_cache = {}

    _NO_EARNINGS_SECTORS = {"Crypto", "Forex", "Futures", "Indices"}

    def ensure_earnings_histories(symbols):
        histories = earnings_histories_data
        # Cap each fetch batch: at 3k+ symbols a full-history Yahoo sweep
        # takes hours; histories accumulate in cache across calls instead.
        # Priority is deterministic UNIVERSE order (not the caller's sort),
        # and asset classes without earnings never consume fetch slots.
        _order = {s: i for i, s in enumerate(market.symbols())}
        missing = [s for s in symbols if s not in histories]
        missing = [s for s in missing
                   if (market.get(s) or {}).get("sector") not in _NO_EARNINGS_SECTORS]
        missing.sort(key=lambda s: _order.get(s, 10 ** 9))
        missing = missing[:200]
        if missing:
            fetcher = earnings_history_fetcher or _fetch_earnings_history_yahoo
            try:
                fetched = fetcher({s: market.get(s)["currency"] for s in missing}) or {}
            except Exception:
                fetched = {}
            for sym, dates in fetched.items():
                fundamentals_cache.save_earnings_history(sym, dates)
            histories.update(fetched)
        return histories

    def ensure_earnings_surprises(sym):
        cached = fundamentals_cache.earnings_surprises(sym)
        if cached:
            return cached
        fetcher = earnings_surprise_fetcher or _fetch_earnings_surprises_yahoo
        try:
            fetched = fetcher({sym: market.get(sym)["currency"]}) or {}
        except Exception:
            fetched = {}
        rows = fetched.get(sym.upper()) or []
        if rows:
            fundamentals_cache.save_earnings_surprises(sym, rows)
        return fundamentals_cache.earnings_surprises(sym)

    def cached_earnings_coverage(market_filter):
        hit = _earn_cov_cache.get(market_filter)
        if hit and hit[0] > time.time():
            return hit[1]
        quotes = market.list_all(market=market_filter)
        histories = ensure_earnings_histories([q["symbol"] for q in quotes])
        surprises = {s: (earnings_data.get(s) or {}).get("avg_abs_surprise_pct")
                     for s in histories}
        payload = {"market": market_filter,
                   **earnings_coverage(market, histories, surprises)}
        _earn_cov_cache[market_filter] = (time.time() + 300, payload)
        return payload

    @app.get("/api/earnings-coverage")
    def api_earnings_coverage():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        return jsonify(cached_earnings_coverage(market_filter))

    _cal_cache = {}

    @app.get("/api/interval-calibration")
    def api_interval_calibration():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        hit = _cal_cache.get(market_filter)
        if hit and hit[0] > time.time():
            return jsonify(hit[1])
        symbols = [q["symbol"] for q in market.list_all(market=market_filter)]
        payload = {"market": market_filter,
                   **interval_calibration(market, symbols)}
        _cal_cache[market_filter] = (time.time() + 300, payload)
        return jsonify(payload)

    _earn_react_cache = {}

    @app.get("/api/earnings-reactions")
    def api_earnings_reactions():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        hit = _earn_react_cache.get(market_filter)
        if hit and hit[0] > time.time():
            return jsonify(hit[1])
        symbols = [q["symbol"] for q in market.list_all(market=market_filter)]
        histories = ensure_earnings_histories(symbols)
        payload = {"market": market_filter,
                   **earnings_reactions(market, histories)}
        _earn_react_cache[market_filter] = (time.time() + 300, payload)
        return jsonify(payload)

    @app.get("/api/relative-accuracy")
    def api_relative_accuracy():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        return jsonify(cached_relative_accuracy(market_filter))

    @app.post("/api/prediction-accuracy/backfill")
    def api_prediction_backfill():
        symbol = request.args.get("symbol", "").upper()
        if symbol and not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        if request.args.get("force") in ("1", "true", "yes"):
            store.clear_backfill()  # re-score history with the current model
        before = store.prediction_log_count()
        attempted = backfill_predictions(market, store,
                                         [symbol] if symbol else None)
        return jsonify(symbol=symbol or "ALL", attempted=attempted,
                       inserted=store.prediction_log_count() - before,
                       total=store.prediction_log_count())

    # -- API: combined digest ------------------------------------------------------
    @app.get("/api/digest")
    def api_digest():
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        if store.prediction_log_count(user_id=current_user_id()) == 0:
            backfill_predictions(market, store)  # seed history on first use
        group_id = request.args.get("group_id")
        if group_id:
            try:
                group_id = int(group_id)
            except ValueError:
                return jsonify(error="group_id must be a number"), 400
            if store.group(group_id, current_user_id()) is None:
                return jsonify(error="Unknown group"), 404
        else:
            group_id = None
        return jsonify(build_digest_payload(current_user_id(), horizon,
                                            group_id=group_id))

    # -- API: digest snapshots -------------------------------------------------------
    @app.post("/api/digests/snapshot")
    def api_digest_snapshot():
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        return jsonify(generate_snapshot(current_user_id(), horizon)), 201

    @app.get("/api/digests/snapshots")
    def api_digest_snapshots():
        try:
            limit = int(request.args.get("limit", 10))
        except ValueError:
            return jsonify(error="limit must be a number"), 400
        limit = max(1, min(limit, 50))
        return jsonify(store.digest_snapshots(current_user_id(), limit=limit))

    @app.get("/api/digests/compare")
    def api_digest_compare():
        snaps = store.digest_snapshots(current_user_id(), limit=2)
        if not snaps:
            return jsonify(current=None, previous=None, comparison=None)
        if len(snaps) == 1:
            return jsonify(current=snaps[0], previous=None, comparison=None)
        current, previous = snaps[0], snaps[1]
        return jsonify(current=current, previous=previous,
                       comparison=compare_snapshots(previous["payload"],
                                                    current["payload"]))

    # -- API: CSV reports ---------------------------------------------------------
    def csv_response(filename, fieldnames, rows):
        buf = io.StringIO(newline="")
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return Response(buf.getvalue(), mimetype="text/csv", headers={
            "Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get("/api/reports/portfolio.csv")
    def report_portfolio():
        rows = [{**h, "country": market.get(h["symbol"])["country"]}
                for h in portfolio_summary()["holdings"]]
        return csv_response("portfolio.csv",
                            ["symbol", "name", "country", "currency", "qty",
                             "avg_buy_price", "price", "value", "pnl", "pnl_pct",
                             "weight_pct"], rows)

    @app.get("/api/reports/predictions.csv")
    def report_predictions():
        market_filter, horizon, err = parse_market_horizon()
        if err:
            return err
        rows = prediction_rows(market_filter, horizon)
        return csv_response(f"predictions_{horizon}d.csv",
                            ["symbol", "name", "country", "currency", "price",
                             "predicted_price", "change_pct", "low", "high",
                             "signal", "confidence", "directional_accuracy_pct",
                             "atm_iv_pct", "sector_relative_change_pct",
                             "sector_relative_signal", "next_earnings_date",
                             "days_to_earnings", "data_source"], rows)

    @app.get("/api/reports/alerts.csv")
    def report_alerts():
        return csv_response("alerts.csv",
                            ["symbol", "name", "country", "condition",
                             "target_price", "current_price", "distance_pct",
                             "status", "note", "triggered_at", "triggered_price",
                             "created_at"], enriched_alerts())

    @app.get("/api/reports/accuracy.csv")
    def report_accuracy():
        payload, err = accuracy_result()
        if err:
            return err
        return csv_response("accuracy_by_symbol.csv",
                            ["symbol", "name", "country", "matured",
                             "directional_accuracy_pct", "mape_pct", "rmse_pct"],
                            payload["by_symbol"])

    @app.get("/api/reports/model-accuracy.csv")
    def report_model_accuracy():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        payload = cached_model_accuracy(market_filter)
        rows = [{"model": m, "horizon_days": h, **a}
                for m, md in payload["models"].items()
                for h, a in md["by_horizon"].items()]
        return csv_response(f"model_accuracy_{market_filter}.csv",
                            ["model", "horizon_days", "matured",
                             "directional_accuracy_pct", "mape_pct", "rmse_pct"], rows)

    @app.get("/api/reports/relative-accuracy.csv")
    def report_relative_accuracy():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        payload = cached_relative_accuracy(market_filter)
        rows = [{"horizon_days": h, **a} for h, a in payload["by_horizon"].items()]
        return csv_response(f"relative_accuracy_{market_filter}.csv",
                            ["horizon_days", "matured",
                             "directional_accuracy_pct", "mae_pp"], rows)

    @app.get("/api/reports/earnings-coverage.csv")
    def report_earnings_coverage():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        payload = cached_earnings_coverage(market_filter)
        rows = [{"horizon_days": h, **a} for h, a in payload["by_horizon"].items()]
        return csv_response(f"earnings_coverage_{market_filter}.csv",
                            ["horizon_days", "n", "coverage_raw_pct",
                             "coverage_widened_pct"], rows)

    # -- API: alert templates ------------------------------------------------------------
    @app.get("/api/alert-templates")
    def api_templates():
        return jsonify(store.templates(current_user_id()))

    @app.post("/api/alert-templates")
    def api_template_save():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        condition = str(data.get("condition", "")).lower()
        if not name or len(name) > 60:
            return jsonify(error="name is required (max 60 chars)"), 400
        if condition not in CONDITIONS:
            return jsonify(error=f"condition must be one of {list(CONDITIONS)}"), 400
        trailing_pct = None
        if condition == "trailing":
            try:
                trailing_pct = float(data["trailing_pct"])
            except (KeyError, TypeError, ValueError):
                return jsonify(error="trailing_pct (number) is required for trailing templates"), 400
            if not 0 < trailing_pct < 90:
                return jsonify(error="trailing_pct must be between 0 and 90"), 400
        row = store.save_template(current_user_id(), name, condition, trailing_pct,
                                  str(data.get("note", ""))[:200])
        return jsonify(row), 201

    @app.delete("/api/alert-templates/<int:tpl_id>")
    def api_template_delete(tpl_id):
        if store.template(tpl_id, current_user_id()) is None:
            return jsonify(error="Unknown template"), 404
        store.delete_template(tpl_id, current_user_id())
        return jsonify(id=tpl_id, removed=True)

    @app.post("/api/alert-templates/<int:tpl_id>/apply")
    def api_template_apply(tpl_id):
        tpl = store.template(tpl_id, current_user_id())
        if tpl is None:
            return jsonify(error="Unknown template"), 404
        data = request.get_json(silent=True) or {}
        symbol = str(data.get("symbol", "")).upper()
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        uid = current_user_id()
        if tpl["condition"] == "trailing":
            current = market.get(symbol)["price"]
            alert = store.alert_add(symbol, "trailing", current, tpl["note"],
                                    user_id=uid, trailing_pct=tpl["trailing_pct"],
                                    peak_price=current)
        else:
            try:
                target = float(data["target_price"])
            except (KeyError, TypeError, ValueError):
                return jsonify(error="target_price (number) is required for above/below templates"), 400
            if target <= 0:
                return jsonify(error="target_price must be positive"), 400
            alert = store.alert_add(symbol, tpl["condition"], target, tpl["note"],
                                    user_id=uid)
        evaluate_alerts_now()
        return jsonify(enrich_alert(store.alert(alert["id"]), market.get(symbol))), 201

    # -- API: notification center ------------------------------------------------------
    @app.get("/api/notifications/telegram")
    def api_telegram_get():
        from alerts import mask_telegram_token
        from brokerdata import decrypt_secret
        uid = current_user_id()
        raw = store.get_setting(uid, "telegram_creds")
        if not raw:
            return jsonify(configured=False, bot_token="", chat_id="")
        try:
            creds = json.loads(decrypt_secret(raw, app.secret_key))
        except Exception:
            return jsonify(configured=False, bot_token="", chat_id="")
        return jsonify(
            configured=True,
            bot_token=mask_telegram_token(creds.get("bot_token", "")),
            chat_id=creds.get("chat_id", ""),
        )

    @app.post("/api/notifications/telegram")
    def api_telegram_save():
        from alerts import mask_telegram_token
        from brokerdata import encrypt_secret
        body = request.get_json(silent=True) or {}
        bot_token = (body.get("bot_token") or "").strip()
        chat_id = str(body.get("chat_id") or "").strip()
        if not bot_token or not chat_id:
            return jsonify(error="bot_token and chat_id are required"), 400
        uid = current_user_id()
        enc = encrypt_secret(json.dumps({"bot_token": bot_token, "chat_id": chat_id}), app.secret_key)
        store.set_setting(uid, "telegram_creds", enc)
        return jsonify(configured=True, bot_token=mask_telegram_token(bot_token), chat_id=chat_id)

    @app.post("/api/notifications/telegram/test")
    def api_telegram_test():
        from alerts import send_telegram_message
        from brokerdata import decrypt_secret
        uid = current_user_id()
        raw = store.get_setting(uid, "telegram_creds")
        if not raw:
            return jsonify(error="Telegram not configured"), 400
        creds = json.loads(decrypt_secret(raw, app.secret_key))
        ok, err = send_telegram_message(
            creds.get("bot_token"),
            creds.get("chat_id"),
            "Test alert from Stock Tracker",
            transport=app.config.get("TELEGRAM_TRANSPORT"),
        )
        return jsonify(ok=ok, error=err)

    @app.get("/api/notifications")
    def api_notifications():
        uid = current_user_id()
        unread_only = request.args.get("unread") in ("1", "true", "yes")
        try:
            limit = int(request.args.get("limit", 50))
            offset = int(request.args.get("offset", 0))
        except ValueError:
            return jsonify(error="limit/offset must be numbers"), 400
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        return jsonify(
            notifications=store.notifications(uid, unread_only=unread_only,
                                              limit=limit, offset=offset),
            unread_count=store.unread_notification_count(uid),
            total=store.count_notifications(uid, unread_only=unread_only))

    @app.post("/api/notifications/<int:nid>/read")
    def api_notification_read(nid):
        note = store.notification(nid)
        if note is None or note["user_id"] != current_user_id():
            return jsonify(error="Unknown notification"), 404
        store.mark_notification_read(nid, current_user_id())
        return jsonify(store.notification(nid))

    @app.post("/api/notifications/read-all")
    def api_notifications_read_all():
        store.mark_all_notifications_read(current_user_id())
        return jsonify(unread_count=0)

    # -- API: screener presets -------------------------------------------------------
    @app.get("/api/screener/presets")
    def api_presets():
        return jsonify(store.presets(current_user_id()))

    @app.post("/api/screener/presets")
    def api_preset_save():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        params = data.get("params")
        if not name or len(name) > 60:
            return jsonify(error="name is required (max 60 chars)"), 400
        if not isinstance(params, dict):
            return jsonify(error="params must be an object"), 400
        clean = {str(k): str(v) for k, v in params.items() if v not in (None, "")}
        return jsonify(store.save_preset(current_user_id(), name, clean)), 201

    @app.delete("/api/screener/presets/<int:preset_id>")
    def api_preset_delete(preset_id):
        mine = {p["id"] for p in store.presets(current_user_id())}
        if preset_id not in mine:
            return jsonify(error="Unknown preset"), 404
        store.delete_preset(preset_id, current_user_id())
        return jsonify(id=preset_id, removed=True)

    # -- API: backtest simulator ---------------------------------------------------------
    def _backtest_params(get):
        try:
            fast = int(get("fast", 20))
            slow = int(get("slow", 50))
            fee = float(get("fee", 0.1))
        except (TypeError, ValueError):
            return None, (jsonify(error="fast/slow must be integers, fee a number"), 400)
        if not (2 <= fast < slow <= 250):
            return None, (jsonify(error="Require 2 <= fast < slow <= 250"), 400)
        if not 0 <= fee <= 5:
            return None, (jsonify(error="fee must be between 0 and 5 (%)"), 400)
        return (fast, slow, fee), None

    def _run_backtest(sym_upper, get, dated=None, dated_ohlc=None):
        """(result, error_response) — shared by GET backtest and save."""
        strategy = (get("strategy") or "sma").lower()
        if strategy not in {"sma", "rsi", "macd", "bollinger", "custom"}:
            return None, (jsonify(error="strategy must be sma, rsi, macd, bollinger or custom"), 400)
        if dated is None:
            dated = market.dated_closes(sym_upper)
        try:
            slip = float(get("slippage", 0) or 0)
        except (TypeError, ValueError):
            return None, (jsonify(error="slippage must be a number"), 400)
        if not 0 <= slip <= 5:
            return None, (jsonify(error="slippage must be between 0 and 5 (%)"), 400)
        if strategy == "custom":
            entry_expr = (get("entry") or "").strip()
            exit_expr = (get("exit") or "")
            try:
                c_fee = float(get("fee", 0.1))
            except (TypeError, ValueError):
                return None, (jsonify(error="fee must be a number"), 400)
            if not 0 <= c_fee <= 5:
                return None, (jsonify(error="fee must be between 0 and 5 (%)"), 400)
            def _flag(v):
                return v is True or str(v).lower() in ("1", "true", "on")

            def _pct_param(name):
                return float(get(name, 0) or 0)

            try:
                if str(get("exec") or "").lower() == "open":
                    margin_pct = _pct_param("margin") or 100.0
                    borrow_rate = _pct_param("borrow")
                    return custom_strategy_ohlc(
                        dated_ohlc if dated_ohlc is not None
                        else market.dated_ohlcv(sym_upper),
                        entry_expr, exit_expr,
                        fee_pct=c_fee, slippage_pct=slip,
                        allow_short=_flag(get("short")),
                        pyramiding=_flag(get("pyramid")),
                        stop_loss_pct=_pct_param("sl"),
                        take_profit_pct=_pct_param("tp"),
                        trailing_pct=_pct_param("trail"),
                        limit_entry_pct=_pct_param("limit"),
                        commission_per_share=_pct_param("cps"),
                        margin_pct=margin_pct,
                        borrow_rate_annual_pct=borrow_rate), None
                return custom_strategy(
                    dated, entry_expr, exit_expr, fee_pct=c_fee,
                    slippage_pct=slip, allow_short=_flag(get("short")),
                    pyramiding=_flag(get("pyramid"))), None
            except (TypeError, ValueError) as exc:
                return None, (jsonify(error=str(exc)), 400)
        if strategy == "bollinger":
            try:
                b_period = int(get("period", 20))
                b_mult = float(get("mult", 2.0))
                b_fee = float(get("fee", 0.1))
            except (TypeError, ValueError):
                return None, (jsonify(error="period must be an integer, mult/fee numbers"), 400)
            if not (2 <= b_period <= 100):
                return None, (jsonify(error="period must be between 2 and 100"), 400)
            if not 0 <= b_fee <= 5:
                return None, (jsonify(error="fee must be between 0 and 5 (%)"), 400)
            try:
                return bollinger_breakout(dated, period=b_period, mult=b_mult,
                                          fee_pct=b_fee, slippage_pct=slip), None
            except ValueError as exc:
                return None, (jsonify(error=str(exc)), 400)
        if strategy == "macd":
            try:
                m_fast = int(get("fast", 12))
                m_slow = int(get("slow", 26))
                m_signal = int(get("signal", 9))
                m_fee = float(get("fee", 0.1))
            except (TypeError, ValueError):
                return None, (jsonify(error="fast/slow/signal must be integers, fee a number"), 400)
            if not 0 <= m_fee <= 5:
                return None, (jsonify(error="fee must be between 0 and 5 (%)"), 400)
            try:
                return macd_strategy(dated, fast=m_fast, slow=m_slow,
                                     signal=m_signal, fee_pct=m_fee,
                                     slippage_pct=slip), None
            except ValueError as exc:
                return None, (jsonify(error=str(exc)), 400)
        if strategy == "rsi":
            try:
                period = int(get("period", 14))
                oversold = float(get("oversold", 30))
                overbought = float(get("overbought", 70))
                fee = float(get("fee", 0.1))
            except (TypeError, ValueError):
                return None, (jsonify(error="period must be an integer, oversold/overbought/fee numbers"), 400)
            if not (2 <= period <= 50):
                return None, (jsonify(error="period must be between 2 and 50"), 400)
            if not 0 <= fee <= 5:
                return None, (jsonify(error="fee must be between 0 and 5 (%)"), 400)
            try:
                return rsi_mean_reversion(dated, period=period, oversold=oversold,
                                          overbought=overbought, fee_pct=fee,
                                          slippage_pct=slip), None
            except ValueError as exc:
                return None, (jsonify(error=str(exc)), 400)
        parsed, err = _backtest_params(get)
        if err:
            return None, err
        fast, slow, fee = parsed
        try:
            return sma_crossover(dated, fast=fast, slow=slow, fee_pct=fee,
                                 slippage_pct=slip), None
        except ValueError as exc:
            return None, (jsonify(error=str(exc)), 400)

    @app.get("/api/stocks/<symbol>/backtest")
    def api_backtest(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        result, err = _run_backtest(symbol.upper(), request.args.get)
        if err:
            return err
        return jsonify(symbol=symbol.upper(), **result)

    @app.get("/api/stocks/<symbol>/backtest/intraday")
    def api_backtest_intraday(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        interval = (request.args.get("interval") or "15m").lower()
        if interval not in {"1m", "5m", "15m", "30m", "60m"}:
            return jsonify(error="interval must be 1m, 5m, 15m, 30m or 60m"), 400
        try:
            days = int(request.args.get("days", 5))
        except (TypeError, ValueError):
            return jsonify(error="days must be a number"), 400
        if not 1 <= days <= 30:
            return jsonify(error="days must be between 1 and 30"), 400
        bars = market.intraday_series(sym, interval, days)
        if not bars:
            return jsonify(error="Intraday data unavailable"), 502
        dated = [(b["date"], float(b["close"])) for b in bars]
        dated_ohlc = [(b["date"], float(b["open"]), float(b["high"]),
                       float(b["low"]), float(b["close"]),
                       float(b.get("volume") or 0)) for b in bars]
        result, err = _run_backtest(sym, request.args.get, dated=dated,
                                    dated_ohlc=dated_ohlc)
        if err:
            return err
        return jsonify(symbol=sym, interval=interval, days=days,
                       bars=len(dated), **result)

    @app.post("/api/stocks/<symbol>/backtest/save")
    def api_backtest_save(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        data = request.get_json(silent=True) or {}
        result, err = _run_backtest(symbol.upper(), lambda k, d=None: data.get(k, d))
        if err:
            return err
        row = _persist_backtest(symbol.upper(), result)
        return jsonify(row), 201

    def _persist_backtest(sym, result):
        if result["strategy"] in ("sma", "macd"):
            fast, slow = result["fast"], result["slow"]
        elif result["strategy"] == "custom":
            fast, slow = 0, 0  # expression lives in the run payload, not columns
        else:  # rsi / bollinger: period in fast, slow unused (0)
            fast, slow = result["period"], 0
        return store.save_backtest(current_user_id(), sym, fast, slow,
                                   result["fee_pct"], result,
                                   strategy=result["strategy"])

    @app.get("/api/backtests/<int:bid>/export")
    def api_backtest_export(bid):
        row = store.backtest(bid, current_user_id())
        if row is None:
            return jsonify(error="Unknown saved backtest"), 404
        strat = row.get("strategy") or "sma"
        payload = {"symbol": row["symbol"], "strategy": strat,
                   "fast": row["fast"], "slow": row["slow"], "fee": row["fee"]}
        if strat in ("rsi", "bollinger"):
            payload["period"] = row["fast"]
        if strat == "custom":
            payload["note"] = "Custom expressions are not stored on saved runs; re-enter entry/exit manually."
        return jsonify(payload)

    @app.post("/api/backtests/import")
    def api_backtest_import():
        data = request.get_json(silent=True) or {}
        sym = str(data.get("symbol", "")).upper()
        if not market.has(sym):
            return jsonify(error="Unknown symbol"), 404
        result, err = _run_backtest(sym, lambda k, d=None: data.get(k, d))
        if err:
            return err
        return jsonify(_persist_backtest(sym, result)), 201

    @app.post("/api/share")
    def api_share_create():
        import hashlib
        import hmac
        import secrets
        from datetime import datetime, timedelta
        body = request.get_json(silent=True) or {}
        kind = str(body.get("kind") or "snapshot").strip()
        raw_payload = body.get("payload")
        if not isinstance(raw_payload, dict):
            return jsonify(error="payload must be a JSON object"), 400
        pii_keys = {"user_id", "userid", "email", "password", "password_hash",
                    "token", "access_token", "refresh_token", "secret", "api_key",
                    "apikey", "owner", "user", "account", "session", "cookie"}

        def strip_pii(obj):
            if isinstance(obj, dict):
                return {k: strip_pii(v) for k, v in obj.items()
                        if str(k).lower().replace("-", "_") not in pii_keys}
            if isinstance(obj, list):
                return [strip_pii(v) for v in obj]
            return obj

        clean = strip_pii(raw_payload)
        if not isinstance(clean, dict):
            clean = {"value": clean}
        clean["_schema"] = 1
        try:
            ttl_hours = int(body.get("ttl_hours", 24) or 24)
        except (TypeError, ValueError):
            return jsonify(error="ttl_hours must be an integer"), 400
        ttl_hours = max(1, min(720, ttl_hours))
        expires_at = (datetime.now() + timedelta(hours=ttl_hours)).isoformat(timespec="seconds")
        token_id = secrets.token_urlsafe(12)
        sig = hmac.new(str(app.secret_key).encode("utf-8"), token_id.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
        token = f"{token_id}.{sig}"
        store.create_share_link(token_id, current_user_id(), kind, clean, expires_at)
        audit("share_create", f"{kind} {token_id}")
        return jsonify(token=token, token_id=token_id, url=f"/share/{token}", expires_at=expires_at), 201

    @app.get("/api/share")
    def api_share_list():
        return jsonify(links=store.list_share_links(current_user_id()))

    @app.get("/share/<token>")
    def public_share_view(token):
        import hashlib
        import hmac
        from datetime import datetime
        if "." not in token:
            return jsonify(error="Invalid share token"), 403
        token_id, sig = token.rsplit(".", 1)
        expected = hmac.new(str(app.secret_key).encode("utf-8"), token_id.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
        if not hmac.compare_digest(sig, expected):
            return jsonify(error="Tampered share token"), 403
        rec = store.get_share_link(token_id)
        if not rec:
            return jsonify(error="Share link not found"), 404
        if rec["revoked"] or rec["expires_at"] < datetime.now().isoformat(timespec="seconds"):
            return jsonify(error="Share link expired or revoked"), 410
        if "application/json" in (request.headers.get("Accept") or ""):
            return jsonify(kind=rec["kind"], payload=rec["payload"], expires_at=rec["expires_at"])
        return render_template("share.html", kind=rec["kind"], payload=rec["payload"], expires_at=rec["expires_at"])

    @app.delete("/api/share/<token_id>")
    def api_share_revoke(token_id):
        ok = store.revoke_share_link(token_id, current_user_id())
        if not ok:
            return jsonify(error="Share link not found"), 404
        audit("share_revoke", token_id)
        return jsonify(revoked=True, token_id=token_id)
    @app.get("/api/billing/plan")
    def api_billing_plan():
        from billing import PLANS, get_user_plan
        plan = get_user_plan(store, current_user_id())
        return jsonify(plan=plan, limits=PLANS[plan])

    @app.post("/api/billing/checkout")
    def api_billing_checkout():
        from billing import PLANS, create_checkout_session
        data = request.get_json(silent=True) or {}
        plan = str(data.get("plan") or "pro")
        if plan not in PLANS or plan == "free":
            return jsonify(error=f"plan must be one of {[p for p in PLANS if p != 'free']}"), 400
        checkout = create_checkout_session(plan, current_user_id(), request.host_url)
        audit("billing_checkout", f"{plan} {checkout['id']}")
        return jsonify(session=checkout), 201

    @app.post("/api/billing/webhook")
    def api_billing_webhook():
        import os
        from billing import (PLANS, parse_webhook_event, set_user_plan,
                             verify_stripe_signature)
        secret = app.config.get("STRIPE_WEBHOOK_SECRET") or os.environ.get("STRIPE_WEBHOOK_SECRET", "")
        raw = request.get_data()
        sig = request.headers.get("Stripe-Signature", "")
        if not verify_stripe_signature(raw, sig, secret):
            return jsonify(error="Invalid Stripe signature"), 400
        ev = parse_webhook_event(raw)
        if ev is None:
            return jsonify(error="Invalid webhook payload"), 400
        obj = ((ev.get("data") or {}).get("object") or {})
        if ev.get("type") == "checkout.session.completed":
            meta = obj.get("metadata") or {}
            try:
                uid = int(meta.get("user_id") or 0)
            except (TypeError, ValueError):
                return jsonify(error="Invalid user_id metadata"), 400
            plan = meta.get("plan") or "pro"
            if plan not in PLANS:
                return jsonify(error="Invalid plan metadata"), 400
            set_user_plan(store, uid, plan,
                          stripe_customer_id=obj.get("customer"),
                          stripe_subscription_id=obj.get("subscription"))
        elif ev.get("type") == "customer.subscription.deleted":
            sub = store.get_subscription_by_stripe(obj.get("id"))
            if sub:
                set_user_plan(store, sub["user_id"], "free", status="canceled")
        return jsonify(received=True)

    @app.post("/api/strategies/export")
    def api_strategies_export():
        body = request.get_json(silent=True) or {}
        try:
            doc = export_strategy_json(
                body.get("name", "custom"),
                body.get("entry", ""),
                body.get("exit", ""),
                params=body.get("params"),
                config=body.get("config"),
            )
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(doc)

    @app.post("/api/strategies/import")
    def api_strategies_import():
        body = request.get_json(silent=True)
        try:
            doc = validate_strategy_json(body)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(doc)

    @app.get("/api/backtests")
    def api_backtests_list():
        return jsonify(store.backtests(current_user_id()))

    @app.delete("/api/backtests/<int:bid>")
    def api_backtest_delete(bid):
        if store.backtest(bid, current_user_id()) is None:
            return jsonify(error="Unknown saved backtest"), 404
        store.delete_backtest(bid, current_user_id())
        return jsonify(id=bid, removed=True)

    # -- API: data quality -------------------------------------------------------------
    @app.get("/api/data-quality")
    def api_data_quality():
        rows = []
        for quote in market.list_all():
            sym = quote["symbol"]
            dated = market.dated_closes(sym) or []
            price_stamp = cache.fetched_at(sym) if cache else None
            age_h = None
            if price_stamp:
                try:
                    age_h = round((datetime.now()
                                   - datetime.fromisoformat(price_stamp)).total_seconds() / 3600, 1)
                except ValueError:
                    age_h = None
            rows.append({
                "symbol": sym, "name": quote["name"], "country": quote["country"],
                "sector": quote["sector"], "data_source": quote["data_source"],
                "real": quote["real"],
                "history_days": len(dated),
                "last_date": dated[-1][0] if dated else None,
                "price_cached": bool(price_stamp),
                "price_cache_age_hours": age_h,
                "fundamentals_cached": sym in fund_data,
                "earnings_cached": sym in earnings_data,
            })
        return jsonify(
            generated_at=datetime.now().isoformat(timespec="seconds"),
            mode=market.mode,
            summary={
                "symbols": len(rows),
                "real": sum(1 for r in rows if r["real"]),
                "simulated": sum(1 for r in rows if not r["real"]),
                "with_fundamentals": sum(1 for r in rows if r["fundamentals_cached"]),
                "with_earnings": sum(1 for r in rows if r["earnings_cached"]),
                "with_price_cache": sum(1 for r in rows if r["price_cached"]),
                "with_prediction_cache": store.prediction_cache_count(),
                "avg_history_days": round(sum(r["history_days"] for r in rows) / len(rows), 1) if rows else 0,
            },
            rows=rows)

    # -- API: JSON export/import ------------------------------------------------------------
    @app.get("/api/export")
    def api_export():
        uid = current_user_id()
        user = store.get_user(uid) if uid else None
        payload = {
            "app": "stock-tracker", "version": 1,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "user": user,
            "watchlist": store.watchlist(uid),
            "holdings": store.holdings(uid),
            "alerts": [{k: a[k] for k in
                        ("symbol", "condition", "target_price", "note", "active")}
                       for a in store.alerts(user_id=uid)],
            "presets": [{"name": p["name"], "params": p["params"]}
                        for p in store.presets(uid)],
        }
        return Response(json.dumps(payload, indent=2),
                        mimetype="application/json", headers={
                            "Content-Disposition": 'attachment; filename="stock-export.json"'})

    @app.post("/api/import")
    def api_import():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="JSON object expected"), 400
        uid = current_user_id()
        counts = {"watchlist_added": 0, "holdings_imported": 0,
                  "alerts_imported": 0, "presets_imported": 0, "skipped": 0}
        try:  # safety snapshot before mutating anything
            counts["backup"] = _write_backup_file().name
        except Exception:
            counts["backup"] = None
        watchlist = data.get("watchlist", [])
        if not isinstance(watchlist, list):
            return jsonify(error="watchlist must be a list"), 400
        for sym in watchlist:
            if isinstance(sym, str) and market.has(sym.upper()):
                store.watchlist_add(sym.upper(), user_id=uid)
                counts["watchlist_added"] += 1
            else:
                counts["skipped"] += 1
        holdings = data.get("holdings", [])
        if not isinstance(holdings, list):
            return jsonify(error="holdings must be a list"), 400
        for h in holdings:
            sym = str((h or {}).get("symbol", "")).upper()
            try:
                qty = float(h["qty"]); buy = float(h["avg_buy_price"])
            except (KeyError, TypeError, ValueError, AttributeError):
                counts["skipped"] += 1
                continue
            if market.has(sym) and qty > 0 and buy > 0:
                store.holding_add(sym, qty, buy, user_id=uid)
                counts["holdings_imported"] += 1
            else:
                counts["skipped"] += 1
        alerts = data.get("alerts", [])
        if not isinstance(alerts, list):
            return jsonify(error="alerts must be a list"), 400
        for a in alerts:
            sym = str((a or {}).get("symbol", "")).upper()
            cond = str(a.get("condition", "")).lower() if isinstance(a, dict) else ""
            try:
                target = float(a["target_price"])
            except (KeyError, TypeError, ValueError, AttributeError):
                counts["skipped"] += 1
                continue
            if market.has(sym) and cond in CONDITIONS and target > 0:
                created = store.alert_add(sym, cond, target,
                                          str(a.get("note", ""))[:200], user_id=uid)
                if a.get("active") is False:
                    store.alert_deactivate(created["id"])
                counts["alerts_imported"] += 1
            else:
                counts["skipped"] += 1
        presets = data.get("presets", [])
        if not isinstance(presets, list):
            return jsonify(error="presets must be a list"), 400
        for p in presets:
            name = str((p or {}).get("name", "")).strip() \
                if isinstance(p, dict) else ""
            params = p.get("params") if isinstance(p, dict) else None
            if name and len(name) <= 60 and isinstance(params, dict):
                store.save_preset(uid, name,
                                  {str(k): str(v) for k, v in params.items()})
                counts["presets_imported"] += 1
            else:
                counts["skipped"] += 1
        audit("import", str(counts))
        return jsonify(counts)

    @app.get("/api/account/audit-log")
    def api_audit_log():
        try:
            limit = int(request.args.get("limit", 100))
        except ValueError:
            return jsonify(error="limit must be a number"), 400
        return jsonify(store.audit_log(current_user_id(),
                                       limit=max(1, min(limit, 500))))

    @app.get("/api/account/audit-chain")
    def api_audit_chain():
        try:
            limit = int(request.args.get("limit", 50))
        except (TypeError, ValueError):
            return jsonify(error="limit must be an integer"), 400
        try:
            before_id = int(request.args["before_id"]) if request.args.get("before_id") else None
        except (TypeError, ValueError):
            return jsonify(error="before_id must be an integer"), 400
        return jsonify(store.audit_entries(
            current_user_id(), action=request.args.get("action") or None,
            before_id=before_id, limit=limit))

    @app.get("/api/account/audit-chain/verify")
    def api_audit_chain_verify():
        ok, bad_id = store.verify_audit_chain()
        return jsonify(ok=ok, first_bad_id=bad_id)

    # -- API: API keys (account) -----------------------------------------------------
    @app.get("/account")
    def account_page():
        return render_template("account.html")

    @app.get("/api/account/api-keys")
    def api_keys_list():
        return jsonify(store.api_keys(current_user_id()))

    @app.post("/api/account/api-keys")
    @plan_limit("api_keys")
    def api_key_create():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()[:60] or "unnamed"
        plaintext, key_hash, prefix = generate_api_key()
        row = store.create_api_key(current_user_id(), name, key_hash, prefix)
        audit("api_key_created", name)
        return jsonify({**{k: row[k] for k in
                           ("id", "name", "prefix", "created_at", "last_used_at")},
                        "key": plaintext}), 201

    @app.delete("/api/account/api-keys/<int:kid>")
    def api_key_delete(kid):
        mine = {k["id"] for k in store.api_keys(current_user_id())}
        if kid not in mine:
            return jsonify(error="Unknown API key"), 404
        store.delete_api_key(kid, current_user_id())
        audit("api_key_revoked", str(kid))
        return jsonify(id=kid, removed=True)

    @app.post("/api/account/api-keys/<int:kid>/rotate")
    def api_key_rotate(kid):
        old = next((k for k in store.api_keys(current_user_id())
                    if k["id"] == kid), None)
        if old is None:
            return jsonify(error="Unknown API key"), 404
        plaintext, key_hash, prefix = generate_api_key()
        row = store.create_api_key(current_user_id(), old["name"], key_hash, prefix)
        # Revoke the old key immediately; only the new plaintext is ever shown.
        store.delete_api_key(kid, current_user_id())
        audit("api_key_rotated", f"{kid}->{row['id']}")
        return jsonify({**{k: row[k] for k in
                           ("id", "name", "prefix", "created_at", "last_used_at")},
                        "key": plaintext, "rotated_from": kid}), 201
    # -- API: workspaces & roles (5.5) ---------------------------------------
    def _workspace_guard(ws_id, action="read"):
        """(workspace, member, error_response). Non-members get 404, never 403,
        so workspace existence is not leaked across tenants."""
        ws = store.workspace(ws_id)
        if ws is None:
            return None, None, (jsonify(error="Workspace not found"), 404)
        member = store.workspace_member(ws_id, current_user_id())
        if member is None:
            return ws, None, (jsonify(error="Workspace not found"), 404)
        if not role_allows(member["role"], action):
            return ws, member, (jsonify(error="Insufficient workspace role",
                                        code="forbidden", role=member["role"],
                                        required=action), 403)
        return ws, member, None

    @app.get("/api/workspaces")
    def api_workspaces():
        return jsonify(workspaces=store.workspaces_for_user(current_user_id()))

    @app.post("/api/workspaces")
    def api_workspace_create():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name") or "").strip()[:80]
        if not name:
            return jsonify(error="name is required"), 400
        ws = store.create_workspace(current_user_id(), name)
        audit("workspace_created", f"{name} ws={ws['id']}")
        return jsonify(workspace=ws, role="admin"), 201

    @app.get("/api/workspaces/<int:ws_id>")
    def api_workspace_detail(ws_id):
        ws, member, err = _workspace_guard(ws_id)
        if err:
            return err
        return jsonify(workspace=ws, role=member["role"],
                       members=store.workspace_members(ws_id))

    @app.post("/api/workspaces/<int:ws_id>/invites")
    def api_workspace_invite(ws_id):
        ws, member, err = _workspace_guard(ws_id, "invite_member")
        if err:
            return err
        data = request.get_json(silent=True) or {}
        role = str(data.get("role") or "viewer")
        if role not in ROLES:
            return jsonify(error=f"role must be one of {list(ROLES)}"), 400
        invite = store.create_workspace_invite(
            ws_id, role=role, email=str(data.get("email") or ""),
            invited_by=current_user_id())
        audit("workspace_invite", f"{ws_id} {role}")
        return jsonify(invite=invite), 201

    @app.post("/api/workspaces/accept")
    def api_workspace_accept():
        data = request.get_json(silent=True) or {}
        token = str(data.get("token") or "").strip()
        if not token:
            return jsonify(error="token is required"), 400
        try:
            member = store.accept_workspace_invite(token, current_user_id())
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        if member is None:
            return jsonify(error="Invite not found"), 404
        audit("workspace_joined", str(member["workspace_id"]))
        return jsonify(member=member)

    @app.patch("/api/workspaces/<int:ws_id>/members/<int:member_id>")
    def api_workspace_member_role(ws_id, member_id):
        ws, member, err = _workspace_guard(ws_id, "change_role")
        if err:
            return err
        data = request.get_json(silent=True) or {}
        role = str(data.get("role") or "")
        if role not in ROLES:
            return jsonify(error=f"role must be one of {list(ROLES)}"), 400
        target = store.workspace_member(ws_id, member_id)
        if target is None:
            return jsonify(error="Workspace member not found"), 404
        admins = [m for m in store.workspace_members(ws_id) if m["role"] == "admin"]
        if target["role"] == "admin" and role != "admin" and len(admins) <= 1:
            return jsonify(error="Cannot demote the last admin"), 400
        store.set_member_role(ws_id, member_id, role)
        audit("workspace_role_changed", f"{ws_id}:{member_id}->{role}")
        return jsonify(member=store.workspace_member(ws_id, member_id))

    @app.delete("/api/workspaces/<int:ws_id>/members/<int:member_id>")
    def api_workspace_member_remove(ws_id, member_id):
        ws, member, err = _workspace_guard(ws_id, "remove_member")
        if err:
            return err
        if store.workspace_member(ws_id, member_id) is None:
            return jsonify(error="Workspace member not found"), 404
        store.remove_workspace_member(ws_id, member_id)
        audit("workspace_member_removed", f"{ws_id}:{member_id}")
        return jsonify(removed=True, member_id=member_id)

    @app.get("/api/stocks/<symbol>/backtest/optimize")
    def api_backtest_optimize(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        try:
            fee = float(request.args.get("fee", 0.1))
            slip = float(request.args.get("slippage", 0) or 0)
        except ValueError:
            return jsonify(error="fee/slippage must be numbers"), 400
        if not 0 <= fee <= 5:
            return jsonify(error="fee must be between 0 and 5 (%)"), 400
        if not 0 <= slip <= 5:
            return jsonify(error="slippage must be between 0 and 5 (%)"), 400
        strategy = (request.args.get("strategy") or "sma").lower()
        optimizers = {"sma": optimize_sma, "rsi": optimize_rsi,
                      "macd": optimize_macd, "bollinger": optimize_bollinger}
        if strategy not in optimizers:
            return jsonify(error="strategy must be sma, rsi, macd or bollinger"), 400
        sort_by = (request.args.get("sort") or "return").lower()
        if sort_by not in {"return", "sharpe", "sortino", "calmar", "robust"}:
            return jsonify(error="sort must be return, sharpe, sortino, calmar or robust"), 400
        return jsonify(symbol=sym, strategy=strategy, sort=sort_by,
                       **optimizers[strategy](market.dated_closes(sym), fee_pct=fee,
                                              slippage_pct=slip, sort_by=sort_by))

    @app.get("/api/stocks/<symbol>/backtest/walkforward")
    def api_backtest_walkforward(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        try:
            fee = float(request.args.get("fee", 0.1))
            slip = float(request.args.get("slippage", 0) or 0)
            windows = int(request.args.get("windows", 5))
        except (TypeError, ValueError):
            return jsonify(error="fee/slippage/windows must be numbers"), 400
        if not 0 <= fee <= 5:
            return jsonify(error="fee must be between 0 and 5 (%)"), 400
        if not 0 <= slip <= 5:
            return jsonify(error="slippage must be between 0 and 5 (%)"), 400
        if not 2 <= windows <= 10:
            return jsonify(error="windows must be between 2 and 10"), 400
        strategy = (request.args.get("strategy") or "sma").lower()
        runners = {"sma": walk_forward_sma, "rsi": walk_forward_rsi,
                   "macd": walk_forward_macd, "bollinger": walk_forward_bollinger}
        if strategy not in runners:
            return jsonify(error="strategy must be sma, rsi, macd or bollinger"), 400
        try:
            result = runners[strategy](market.dated_closes(sym), fee_pct=fee,
                                       slippage_pct=slip, windows=windows)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(symbol=sym, strategy=strategy, **result)

    @app.post("/api/backtest/<symbol>/sweep")
    def api_backtest_sweep(symbol):
        sym = symbol.upper()
        if not market.get(sym):
            return jsonify(error=f"Unknown symbol: {sym}"), 404
        body = request.get_json(silent=True) or {}
        entry_expr = (body.get("entry") or "").strip()
        exit_expr = (body.get("exit") or "").strip()
        param_grid = body.get("param_grid")
        sort_by = (body.get("sort_by") or "return").lower()
        if sort_by not in ("return", "sharpe"):
            return jsonify(error="sort_by must be return or sharpe"), 400
        try:
            fee = float(body.get("fee", 0.1) if body.get("fee") is not None else 0.1)
            slip = float(body.get("slippage", 0) or 0)
        except (TypeError, ValueError):
            return jsonify(error="fee/slippage must be numbers"), 400
        if not 0 <= fee <= 5 or not 0 <= slip <= 5:
            return jsonify(error="fee and slippage must be between 0 and 5 (%)"), 400
        try:
            result = walk_forward_custom(
                market.dated_closes(sym),
                entry_expr,
                exit_expr,
                param_grid=param_grid,
                fee_pct=fee,
                slippage_pct=slip,
                sort_by=sort_by,
                allow_short=bool(body.get("allow_short", False)),
                pyramiding=bool(body.get("pyramiding", False)),
            )
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(symbol=sym, **result)

    @app.get("/api/relative-buckets")
    def api_relative_buckets():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        uid = current_user_id()
        if store.prediction_log_count(user_id=uid) == 0:
            backfill_predictions(market, store)
        rows = store.prediction_log(user_id=uid)
        symbols = {r["symbol"] for r in rows}
        meta = {s: market.get(s) for s in symbols}
        if market_filter != "ALL":
            rows = [r for r in rows
                    if (meta.get(r["symbol"]) or {}).get("country") == market_filter]
        dated = {s: market.dated_closes(s) for s in symbols}
        basket = {s: market.peer_basket_dated(s)[0] for s in symbols}
        return jsonify(market=market_filter,
                       **relative_bucket_accuracy(rows, dated, basket))

    _corr_cache = {}

    @app.get("/api/correlations")
    def api_correlations():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        try:
            lookback = int(request.args.get("lookback", 252))
        except ValueError:
            return jsonify(error="lookback must be a number"), 400
        if not 30 <= lookback <= 1000:
            return jsonify(error="lookback must be between 30 and 1000"), 400
        key = (market_filter, lookback)
        hit = _corr_cache.get(key)
        if hit and hit[0] > time.time():
            return jsonify(hit[1])
        symbols = [q["symbol"] for q in market.list_all(market=market_filter)]
        payload = {"market": market_filter,
                   **correlation_matrix(market, symbols, lookback)}
        _corr_cache[key] = (time.time() + 300, payload)
        return jsonify(payload)

    @app.get("/correlations")
    def correlations_page():
        return render_template("correlations.html")

    _breadth_cache = {}

    @app.get("/api/sector-rotation")
    def api_sector_rotation():
        market_filter = (request.args.get("market") or "IN").upper()
        if market_filter == "ALL":
            out = {c: sector_rotation(market, c)["sectors"] for c in ("IN", "US")}
            return jsonify(market="ALL", sectors_by_market=out)
        if market_filter not in {"IN", "US"}:
            return jsonify(error="market must be IN, US or ALL"), 400
        return jsonify(**sector_rotation(market, market_filter))

    @app.get("/api/market-breadth")
    def api_market_breadth():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        hit = _breadth_cache.get(market_filter)
        if hit and hit[0] > time.time():
            return jsonify(hit[1])
        quotes = market.list_all(market=market_filter)
        symbols = [q["symbol"] for q in quotes]
        by_sector = {}
        for sector in sorted({q["sector"] for q in quotes}):
            by_sector[sector] = market_breadth(
                market, [q["symbol"] for q in quotes if q["sector"] == sector])
        payload = {"market": market_filter,
                   **market_breadth(market, symbols),
                   "advance_decline": breadth_advance_decline(market, symbols),
                   "by_sector": by_sector}
        _breadth_cache[market_filter] = (time.time() + 300, payload)
        return jsonify(payload)

    _index_cache = {"at": 0.0, "data": []}

    def cached_indices():
        if _index_cache["data"] and time.time() - _index_cache["at"] < 300:
            return _index_cache["data"]
        fetcher = indices_fetcher
        if fetcher is None:
            from realdata import fetch_indices as _fetch_indices_yahoo
            fetcher = _fetch_indices_yahoo
        try:
            data = fetcher() or []
        except Exception:
            data = _index_cache["data"]
        if data:
            _index_cache.update(at=time.time(), data=data)
        return _index_cache["data"]

    @app.get("/api/indices")
    def api_indices():
        return jsonify(indices=cached_indices(),
                       options_indices=sorted(INDEX_OPTIONS),
                       fetched_at=datetime.fromtimestamp(_index_cache["at"]).isoformat()
                       if _index_cache["at"] else None)

    # -- API: user settings ------------------------------------------------------------
    SETTING_KEYS = {
        "theme": {"dark", "light"},
        "base_currency": {"USD", "INR"},
        "digest_frequency": {"immediate", "daily", "off"},
        "default_horizon": {"1", "7", "30", "90"},
        "paper_auto_alerts": {"0", "1"},
        "locale": set(SUPPORTED_LOCALES),
        "display_currency": set(SUPPORTED_CURRENCIES),
    }

    @app.get("/api/i18n")
    def api_i18n():
        settings = store.settings(current_user_id())
        locale = str(settings.get("locale") or "en")
        currency = str(settings.get("display_currency") or "USD")
        if locale not in SUPPORTED_LOCALES:
            locale = "en"
        if currency not in SUPPORTED_CURRENCIES:
            currency = "USD"
        return jsonify(
            locale=locale, currency=currency,
            supported_locales=list(SUPPORTED_LOCALES),
            supported_currencies=list(SUPPORTED_CURRENCIES),
            strings=catalogue(locale),
            display_example=format_currency(
                convert_fx(1234.56, "USD", currency), currency, locale))

    @app.get("/api/account/settings")
    def api_settings_get():
        return jsonify(store.settings(current_user_id()))

    @app.put("/api/account/settings")
    def api_settings_put():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict) or not data:
            return jsonify(error="JSON object of settings expected"), 400
        for key, value in data.items():
            if key == "webhook_url":
                v = str(value)
                if v and not v.startswith(("http://", "https://")):
                    return jsonify(error="webhook_url must start with http:// or https://"), 400
                continue
            if key == "webhook_secret":
                if len(str(value)) > 128:
                    return jsonify(error="webhook_secret max 128 chars"), 400
                continue
            if key == "paper_qty":
                try:
                    _pq = float(value)
                except (TypeError, ValueError):
                    return jsonify(error="paper_qty must be a number"), 400
                if not 0 < _pq <= 10000:
                    return jsonify(error="paper_qty must be between 0 and 10000"), 400
                continue
            if key not in SETTING_KEYS:
                return jsonify(error=f"Unknown setting: {key}"), 400
            if str(value) not in SETTING_KEYS[key]:
                return jsonify(error=f"Invalid value for {key}: {value}"), 400
        uid = current_user_id()
        for key, value in data.items():
            store.set_setting(uid, key, value)
        if data.get("digest_frequency") == "immediate":
            flush_pending(uid)  # switching to immediate releases queued events
        audit("settings_changed", ",".join(sorted(data)))
        return jsonify(store.settings(uid))

    @app.get("/api/webhooks/deliveries")
    def api_webhook_deliveries():
        try:
            limit = int(request.args.get("limit", 50))
        except (TypeError, ValueError):
            return jsonify(error="limit must be an integer"), 400
        if not 1 <= limit <= 200:
            return jsonify(error="limit must be between 1 and 200"), 400
        rows = store.list_webhook_deliveries(current_user_id(), limit=limit)
        return jsonify(deliveries=[{
            "id": r["id"], "event_id": r["event_id"],
            "event_type": r["event_type"], "status": r["status"],
            "attempts": r["attempts"], "max_attempts": r["max_attempts"],
            "next_attempt_at": r["next_attempt_at"],
            "last_status": r["last_status"], "last_error": r["last_error"],
            "created_at": r["created_at"], "delivered_at": r["delivered_at"],
        } for r in rows])

    @app.post("/api/webhooks/deliveries/<int:delivery_id>/replay")
    def api_webhook_replay(delivery_id):
        row = store.webhook_delivery(delivery_id)
        if row is None or row["user_id"] != current_user_id():
            return jsonify(error="Webhook delivery not found"), 404
        updated = webhook_dispatcher.replay(delivery_id,
                                            user_id=current_user_id())
        if updated is None:
            return jsonify(error="Webhook delivery not found"), 404
        return jsonify(replayed=True, id=updated["id"],
                       status=updated["status"], attempts=updated["attempts"])

    @app.get("/settings")
    def settings_page():
        return render_template("settings.html")

    # -- API: news -----------------------------------------------------------------
    @app.get("/api/stocks/<symbol>/news")
    def api_news(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        row = news_data.get(symbol.upper())
        return jsonify(symbol=symbol.upper(),
                       items=(row or {}).get("items", []),
                       fetched_at=(row or {}).get("fetched_at"),
                       cached=bool(row))

    @app.post("/api/stocks/<symbol>/news/refresh")
    def api_news_refresh(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        if refresh_news(symbol.upper()) is None:
            return jsonify(error="News unavailable from provider"), 502
        row = news_data[symbol.upper()]
        return jsonify(symbol=symbol.upper(), items=row["items"],
                       fetched_at=row["fetched_at"], cached=True)

    _leader_cache = {}

    @app.get("/api/leaderboards")
    def api_leaderboards():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        hit = _leader_cache.get(market_filter)
        if hit and hit[0] > time.time():
            return jsonify(hit[1])
        symbols = [q["symbol"] for q in market.list_all(market=market_filter)]
        payload = {"market": market_filter,
                   **momentum_leaderboard(market, symbols)}
        _leader_cache[market_filter] = (time.time() + 300, payload)
        return jsonify(payload)

    @app.get("/leaderboards")
    def leaderboards_page():
        return render_template("leaderboards.html")

    _peer_cache = {}

    @app.get("/api/stocks/<symbol>/seasonality")
    def api_seasonality(symbol):
        sym = symbol.upper()
        if not market.has(sym):
            return jsonify(error="Unknown symbol"), 404
        try:
            permutations = int(request.args.get("permutations", 1000))
        except (TypeError, ValueError):
            return jsonify(error="permutations must be an integer"), 400
        if not 100 <= permutations <= 5000:
            return jsonify(error="permutations must be between 100 and 5000"), 400
        mode = request.args.get("mode")
        if mode is not None and mode not in ("month", "weekday"):
            return jsonify(error="mode must be month or weekday"), 400
        modes = (mode,) if mode else ("month", "weekday")
        return jsonify(symbol=sym, **analyze_seasonality(
            market.dated_closes(sym), modes=modes, permutations=permutations))

    @app.get("/api/stocks/<symbol>/correlated-peers")
    def api_correlated_peers(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        sym = symbol.upper()
        hit = _peer_cache.get(sym)
        if hit and hit[0] > time.time():
            return jsonify(hit[1])
        payload = most_correlated_peers(market, sym)
        _peer_cache[sym] = (time.time() + 300, payload)
        return jsonify(payload)

    @app.get("/api/stocks/<symbol>/peer-comparison")
    def api_peer_comparison(symbol):
        sym = symbol.upper()
        if not market.has(sym):
            return jsonify(error="Unknown symbol"), 404
        try:
            limit = int(request.args.get("limit", 5))
        except (TypeError, ValueError):
            return jsonify(error="limit must be an integer"), 400
        if not 1 <= limit <= 20:
            return jsonify(error="limit must be between 1 and 20"), 400
        meta = {}
        for s in market.symbols():
            q = market.get(s) or {}
            meta[s] = {"sector": q.get("sector"), "country": q.get("country"),
                       "market_cap": (fund_data.get(s) or {}).get("market_cap")}
        return jsonify(peer_comparison(sym, meta, fund_data, limit=limit))

    @app.get("/api/stocks/<symbol>/segments")
    def api_stock_segments(symbol):
        sym = symbol.upper()
        quote = market.get(sym)
        if not quote:
            return jsonify(error="Unknown symbol"), 404
        cached = fundamentals_cache.segments(sym)
        if cached is not None:
            return jsonify(symbol=sym, **cached, cached=True)
        if request.args.get("refresh") not in ("1", "true", "yes"):
            return jsonify(symbol=sym, segments=[], fetched_at=None, cached=False,
                           message="No cached segment data; pass refresh=1 to fetch.")
        fetcher = app.config.get("SEGMENTS_FETCHER")
        if fetcher is None:
            return jsonify(error="Segment fetching is not configured"), 502
        try:
            fetched = fetcher({sym: quote["currency"]})
        except Exception:
            return jsonify(error="Segment data unavailable from provider"), 502
        rows = (fetched or {}).get(sym) or []
        if not rows:
            return jsonify(symbol=sym, segments=[], fetched_at=None, cached=False,
                           message="Provider has no segment breakdown for this symbol.")
        saved = fundamentals_cache.save_segments(sym, rows)
        return jsonify(symbol=sym, **saved, cached=False)

    # -- API: self-hosted docs -------------------------------------------------------------
    ENDPOINTS = [
        ("Market", "GET", "/api/health", "Mode, real/simulated/cached symbol counts"),
        ("Notifications", "GET", "/api/webhooks/deliveries?limit=", "Outbound webhook delivery log (status, attempts, errors)"),
        ("Notifications", "POST", "/api/webhooks/deliveries/<int:delivery_id>/replay", "Replay a failed/dead-letter webhook delivery"),
        ("Portfolio", "GET", "/api/paper-trades/tax?jurisdiction=", "FIFO realized gains: India STCG/LTCG by FY or US-style annual summary"),
        ("Market", "GET", "/metrics", "Process metrics: HTTP/job counters and timings (JSON)"),
        ("Market", "GET", "/api/stocks/<symbol>/seasonality?mode=&permutations=", "Significance+stability gated month/weekday seasonality (descriptive)"),
        ("Portfolio", "GET", "/api/paper-trades/stress?scenario=", "Beta/sector stress scenarios for the paper portfolio"),
        ("Market", "GET", "/api/stocks?q=&sort=&order=&market=", "All quotes (market=ALL|US|IN)"),
        ("Market", "GET", "/api/stocks/<symbol>", "Single quote incl. data source"),
        ("Predictions", "GET", "/api/stocks/<symbol>/narrative?horizon=", "Grounded forecast narrative (local LLM opt-in, template fallback)"),
        ("Market", "GET", "/api/stocks/<symbol>/history?range=&format=&agg=", "Close or OHLC series (agg=week|month)"),
        ("Market", "GET", "/api/indices", "Headline indices + USD/INR (cached 5m)"),
        ("Market", "GET", "/api/market-flows?days=", "FII/DII daily net flows (cached 5m)"),
        ("Market", "GET", "/api/sector-rotation?market=", "RRG-style sector rotation (RS ratio/momentum vs country basket)"),
        ("Market", "GET", "/api/market-status", "US/India open-closed status (weekend/holiday-aware)"),
        ("Market", "GET", "/api/stream", "SSE live stream (tick + notification events)"),
        ("Market", "GET", "/api/market-breadth?market=", "Breadth stats overall + by sector"),
        ("Market", "GET", "/api/correlations?market=&lookback=", "Pairwise return correlations"),
        ("Comparison", "GET", "/api/compare?symbols=&range=", "Normalized multi-symbol series + returns"),
        ("Market", "GET", "/api/leaderboards?market=", "Top/laggard movers 1/7/30/90d"),
        ("Predictions", "GET", "/api/stocks/<symbol>/prediction?horizon=", "Full forecast: horizons, sector-relative, earnings, MC fan"),
        ("Predictions", "GET", "/api/predictions?market=&horizon=", "Forecasts for all stocks"),
        ("Predictions", "GET", "/api/stocks/<symbol>/prediction-history?horizon=", "Logged forecast history for a symbol"),
        ("Predictions", "GET", "/api/screener?...", "Filter by signal/RSI/sector/fundamentals/earnings; format=csv downloads CSV; fast=1 quotes-only"),
        ("Predictions", "POST", "/api/screener/warm?market=", "Start background forecast precomputation"),
        ("Predictions", "GET", "/api/screener/warm/status", "Forecast warming progress"),
        ("Jobs", "POST", "/api/jobs", "Enqueue background job (ping, warm_forecasts)"),
        ("Jobs", "GET", "/api/jobs", "List your background jobs"),
        ("Jobs", "GET", "/api/jobs/<int:jid>", "Job status/progress/result"),
        ("Predictions", "GET", "/api/stocks/<symbol>/backtest?fast=&slow=&fee=&strategy=", "SMA / RSI / MACD / Bollinger backtest strategies"),
        ("Predictions", "GET", "/api/stocks/<symbol>/backtest/intraday?interval=&days=", "Strategy backtest on intraday bars"),
        ("Predictions", "POST", "/api/stocks/<symbol>/backtest/save", "Run and save a backtest"),
        ("Predictions", "POST", "/api/share", "Create an expiring HMAC-signed read-only share link"),
        ("Predictions", "GET", "/api/share", "List your share links (revoked/expiry status)"),
        ("Predictions", "GET", "/share/<token>", "View a read-only shared snapshot (403 tampered, 410 expired/revoked)"),
        ("Predictions", "DELETE", "/api/share/<token_id>", "Revoke a share link immediately"),
        ("Settings", "GET", "/api/billing/plan", "Get current user plan and limits"),
        ("Settings", "POST", "/api/billing/checkout", "Create a sandbox checkout session for a paid plan"),
        ("Settings", "POST", "/api/billing/webhook", "Stripe webhook (HMAC verified, timestamp tolerance)"),
        ("Notifications", "GET", "/api/notifications/telegram", "Get masked Telegram alert config"),
        ("Notifications", "POST", "/api/notifications/telegram", "Save encrypted Telegram bot token and chat_id"),
        ("Notifications", "POST", "/api/notifications/telegram/test", "Send a test Telegram alert"),
        ("Predictions", "GET", "/api/backtests", "List saved backtests"),
        ("Predictions", "GET", "/api/backtests/<int:bid>/export", "Export a saved backtest's parameters as JSON"),
        ("Predictions", "POST", "/api/backtests/import", "Import backtest parameters (run + save)"),
        ("Predictions", "DELETE", "/api/backtests/<int:bid>", "Delete saved backtest"),
        ("Predictions", "POST", "/api/backtest/<symbol>/sweep", "Parameterised walk-forward sweep for custom strategies (OOS-ranked)"),
        ("Predictions", "POST", "/api/strategies/export", "Export strategy DSL + params + config as strategy-v1 JSON"),
        ("Predictions", "POST", "/api/strategies/import", "Validate and import a strategy-v1 JSON payload"),
        ("Predictions", "GET", "/api/stocks/<symbol>/backtest/optimize?strategy=&sort=", "Split-half parameter search; rank by return/sharpe/sortino/calmar/robust"),
        ("Predictions", "GET", "/api/stocks/<symbol>/backtest/walkforward?strategy=&windows=", "Expanding-window walk-forward: adaptive + fixed-param out-of-sample ranking"),
        ("Accuracy", "GET", "/api/prediction-accuracy?market=&source=&horizon=", "Score logged forecasts vs actuals"),
        ("Accuracy", "GET", "/api/prediction-accuracy/maturing?days=", "Pending live predictions by estimated maturity date"),
        ("Accuracy", "GET", "/api/model-accuracy?market=", "Per-model accuracy at backfill origins"),
        ("Accuracy", "GET", "/api/stocks/<symbol>/model-accuracy", "Per-model accuracy for one symbol"),
        ("Accuracy", "GET", "/api/relative-accuracy?market=", "Sector-relative signal accuracy"),
        ("Accuracy", "GET", "/api/relative-buckets?market=", "What happened after Out/Neutral/Underperform calls"),
        ("Accuracy", "GET", "/api/interval-calibration?market=", "80% interval coverage by horizon/confidence"),
        ("Accuracy", "GET", "/api/stocks/<symbol>/interval-calibration", "80% interval coverage for one symbol"),
        ("Accuracy", "POST", "/api/prediction-accuracy/backfill?symbol=&force=", "Seed/re-score walk-forward log"),
        ("Watchlist", "GET/POST", "/api/watchlist", "List / add watched symbols"),
        ("Watchlist", "POST", "/api/watchlist/import", "Bulk-add symbols from CSV text"),
        ("Watchlist", "DELETE", "/api/watchlist/<symbol>", "Remove from watchlist"),
        ("Watchlist", "GET", "/api/watchlist/groups", "Named watchlist groups"),
        ("Watchlist", "POST", "/api/watchlist/groups", "Create group"),
        ("Watchlist", "DELETE", "/api/watchlist/groups/<int:group_id>", "Delete group"),
        ("Watchlist", "POST", "/api/watchlist/groups/<int:group_id>/members", "Add group member"),
        ("Watchlist", "DELETE", "/api/watchlist/groups/<int:group_id>/members/<symbol>", "Remove group member"),
        ("Watchlist", "GET", "/api/watchlist/digest", "Watchlist quotes + 30d forecasts + MTF + news sentiment + nearest alerts"),
        ("Portfolio", "GET", "/api/portfolio", "Holdings, totals, FX-converted combined totals"),
        ("Portfolio", "POST", "/api/portfolio", "Add/average a holding"),
        ("Portfolio", "POST", "/api/portfolio/import-csv", "Import holdings from broker CSV"),
        ("Portfolio", "GET/POST", "/api/paper-trades", "Paper-trading journal + position summary"),
        ("Portfolio", "POST", "/api/paper-trades/from-backtest", "Open/close paper position following a backtest strategy's current stance"),
        ("Portfolio", "DELETE", "/api/paper-trades/<int:tid>", "Delete a paper trade"),
        ("Portfolio", "DELETE", "/api/portfolio/<symbol>", "Remove holding"),
        ("Portfolio", "GET", "/api/portfolio/forecast?horizon=", "Forecast value per holding + per-currency totals"),
        ("Portfolio", "GET", "/api/portfolio/drift", "Equal-weight drift + suggested trades"),
        ("Reports", "GET", "/api/portfolio/rebalance.csv", "Rebalance order ticket CSV"),
        ("Portfolio", "GET", "/api/portfolio/sector-allocation", "Sector weights per currency (+combined USD)"),
        ("Portfolio", "GET", "/api/portfolio/risk", "Volatility/drawdown/beta + equity curve"),
        ("Portfolio", "GET", "/api/paper-trades/risk?confidence=&threshold=", "Paper portfolio VaR (hist/param), correlation matrix, beta, concentration warnings"),
        ("Portfolio", "GET", "/api/portfolio/backtest?fast=&slow=&fee=&strategy=", "Strategy backtest (sma/rsi/macd/bollinger/custom) on the whole portfolio"),
        ("Portfolio", "GET", "/api/portfolio/rebalance-backtest?freq=&fee=&slippage=", "Periodic equal-weight rebalance backtest"),
        ("Portfolio", "GET", "/api/portfolio/backtest/optimize?strategy=&sort=", "Split-half grid search on portfolio series; same ranking options"),
        ("Portfolio", "GET", "/api/portfolio/optimize", "Mean-variance optimized weights + frontier"),
        ("Portfolio", "GET", "/api/portfolio/tax-buckets", "≤365d vs >365d unrealised gains"),
        ("Alerts", "GET/POST", "/api/alerts", "List / create price alerts"),
        ("Alerts", "PATCH/DELETE", "/api/alerts/<int:alert_id>", "Reactivate/deactivate / delete alert"),
        ("Alerts", "GET/POST", "/api/alert-templates", "Reusable alert configurations"),
        ("Alerts", "DELETE", "/api/alert-templates/<int:tpl_id>", "Delete template"),
        ("Alerts", "POST", "/api/alert-templates/<int:tpl_id>/apply", "Create alert from template"),
        ("Alerts", "GET/POST", "/api/fundamental-alerts", "Metric crossing alerts: P/E, analyst upside/recommendation, RSI, MTF score, news sentiment, IV percentile"),
        ("Alerts", "DELETE", "/api/fundamental-alerts/<int:fid>", "Delete fundamental alert"),
        ("Alerts", "GET/POST", "/api/formula-alerts", "Custom formula-crossing alerts (fires when expression crosses above 0)"),
        ("Alerts", "DELETE", "/api/formula-alerts/<int:fid>", "Delete formula alert"),
        ("Alerts", "GET/POST", "/api/strategy-alerts", "Custom-DSL strategy signal alerts (notify on new backtest trade)"),
        ("Alerts", "DELETE", "/api/strategy-alerts/<int:sid>", "Delete strategy alert"),
        ("Notifications", "GET", "/api/notifications?unread=&limit=&offset=", "Notification center feed"),
        ("Notifications", "POST", "/api/notifications/<int:nid>/read", "Mark one read"),
        ("Notifications", "POST", "/api/notifications/read-all", "Mark all read"),
        ("Reports", "GET", "/api/reports/portfolio.csv", "Holdings CSV"),
        ("Reports", "GET", "/api/reports/predictions.csv?market=&horizon=", "Forecasts CSV"),
        ("Reports", "GET", "/api/reports/alerts.csv", "Alerts CSV"),
        ("Reports", "GET", "/api/reports/accuracy.csv", "Accuracy by symbol CSV"),
        ("Reports", "GET", "/api/reports/model-accuracy.csv", "Per-model accuracy CSV"),
        ("Reports", "GET", "/api/reports/relative-accuracy.csv", "Relative-signal accuracy CSV"),
        ("Reports", "GET", "/api/reports/earnings-coverage.csv", "Earnings interval coverage CSV"),
        ("Digest", "GET", "/api/digest?horizon=", "Combined watchlist+forecast+accuracy+leaders"),
        ("Digest", "POST", "/api/digests/snapshot", "Save a digest snapshot now"),
        ("Digest", "GET", "/api/digests/snapshots?limit=", "Past snapshots"),
        ("Digest", "GET", "/api/digests/compare", "Week-over-week deltas between latest snapshots"),
        ("Fundamentals", "GET", "/api/stocks/<symbol>/fundamentals", "Market cap/P/E/yield/analyst targets (cached)"),
        ("Fundamentals", "GET", "/api/stocks/<symbol>/financials", "Annual statements history + shareholding + statement ratios"),
        ("Fundamentals", "POST", "/api/stocks/<symbol>/financials/refresh", "Refresh statements/shareholding from providers"),
        ("Fundamentals", "GET", "/api/stocks/<symbol>/corporate-actions", "Full dividend + split history (cached)"),
        ("Fundamentals", "POST", "/api/stocks/<symbol>/corporate-actions/refresh", "Refresh dividend/split history"),
        ("Layouts", "GET/POST", "/api/layouts", "Saved chart layouts (per user)"),
        ("Layouts", "DELETE", "/api/layouts/<int:lid>", "Delete saved layout"),
        ("BrokerData", "GET/PUT", "/api/broker-credentials", "BYOK broker credentials (encrypted, masked in responses)"),
        ("BrokerData", "DELETE", "/api/broker-credentials/<provider>", "Delete broker credentials"),
        ("BrokerData", "GET", "/api/broker-quote?symbol=&provider=", "Live quote via user's own broker account"),
        ("BrokerData", "POST", "/api/broker-credentials/test", "Test broker credentials with a live quote"),
        ("BrokerData", "GET", "/api/brokers/upstox/connect", "Start Upstox OAuth connection"),
        ("BrokerData", "GET", "/api/brokers/upstox/callback", "Complete Upstox OAuth connection"),
        ("BrokerData", "GET", "/api/brokers/upstox/status", "Upstox connection status"),
        ("BrokerData", "POST", "/api/brokers/upstox/disconnect", "Disconnect Upstox"),
        ("BrokerData", "GET", "/api/brokers/upstox/profile", "Upstox user profile"),
        ("BrokerData", "GET", "/api/brokers/upstox/holdings", "Upstox long-term holdings"),
        ("BrokerData", "GET", "/api/brokers/upstox/positions", "Upstox open positions"),
        ("BrokerData", "GET", "/api/brokers/upstox/orders", "Upstox order history"),
        ("BrokerData", "GET", "/api/brokers/upstox/candles", "Upstox historical or intraday candles (intraday=1)"),
        ("BrokerData", "POST", "/api/brokers/upstox/stream", "Start Upstox live market stream"),
        ("BrokerData", "GET", "/api/brokers/upstox/stream", "Upstox live stream status"),
        ("BrokerData", "DELETE", "/api/brokers/upstox/stream", "Stop Upstox live market stream"),
        ("Data", "POST", "/api/data/bhavcopy", "Import one day of official NSE/BSE bhavcopy EOD bars into the price cache"),
        ("Fundamentals", "GET", "/api/stocks/<symbol>/quarterly", "Quarterly statements history (cached)"),
        ("Fundamentals", "POST", "/api/stocks/<symbol>/quarterly/refresh", "Refresh quarterly statements"),
        ("Fundamentals", "GET", "/api/stocks/<symbol>/insider", "Insider transactions (cached, best-effort)"),
        ("Fundamentals", "POST", "/api/stocks/<symbol>/insider/refresh", "Refresh insider transactions"),
        ("Fundamentals", "GET", "/api/stocks/<symbol>/holders", "Top institutional holders (cached, best-effort)"),
        ("Fundamentals", "POST", "/api/stocks/<symbol>/holders/refresh", "Refresh institutional holders"),
        ("Fundamentals", "POST", "/api/stocks/<symbol>/fundamentals/refresh", "Refresh from Yahoo"),
        ("Fundamentals", "POST", "/api/fundamentals/refresh?market=", "Bulk refresh"),
        ("Earnings", "GET", "/api/stocks/<symbol>/earnings", "Next/last earnings, surprise stats (cached)"),
        ("Earnings", "POST", "/api/stocks/<symbol>/earnings/refresh", "Refresh earnings for one symbol"),
        ("Earnings", "POST", "/api/earnings/refresh?market=", "Bulk earnings refresh"),
        ("Earnings", "GET", "/api/earnings-coverage?market=", "Raw vs widened interval coverage at earnings"),
        ("Earnings", "GET", "/api/earnings-reactions?market=", "Avg earnings-day moves + 5d drift"),
        ("Earnings", "GET", "/api/earnings/upcoming?days=", "Next 30d earnings countdown (cached)"),
        ("Earnings", "GET", "/api/stocks/<symbol>/earnings-events", "Historical earnings-day reactions + 5d drift"),
        ("Earnings", "GET", "/api/stocks/<symbol>/earnings-surprises", "Historical EPS surprises per earnings date (cached)"),
        ("Earnings", "GET", "/api/stocks/<symbol>/options", "Options-implied move (cached, US chains)"),
        ("Earnings", "POST", "/api/stocks/<symbol>/options/refresh", "Refresh options summary"),
        ("Earnings", "POST", "/api/options/refresh-all?market=", "Refresh options summaries (+IV snapshots) for all symbols"),
        ("Earnings", "GET", "/api/options/oi-history?symbol=&days=", "Per-strike OI time-series, PCR trend, and max pain from stored snapshots"),
        ("Earnings", "GET", "/api/stocks/<symbol>/options/iv-history", "ATM IV snapshot history + percentile stats"),
        ("Earnings", "GET", "/api/stocks/<symbol>/options/analytics?kind=&expiry=&r=", "Per-strike IV solver, Black-Scholes Greeks, ATM IV, skew, IV rank/percentile"),
        ("Earnings", "GET", "/api/stocks/<symbol>/options/iv-surface?expiries=", "IV by strike across expiries (surface)"),
        ("Earnings", "GET", "/api/stocks/<symbol>/options/chain?expiry=", "Full options chain (near-ATM)"),
        ("Earnings", "POST", "/api/stocks/<symbol>/options/chain/refresh", "Refresh options chain"),
        ("Earnings", "GET", "/api/stocks/<symbol>/options/oi-changes?expiry=", "Open-interest changes between last two chain fetches"),
        ("Alerts", "GET/POST", "/api/oi-alerts", "Notify when a strike's OI moves >= threshold % between chain fetches"),
        ("Alerts", "DELETE", "/api/oi-alerts/<int:oid>", "Delete OI alert"),
        ("Earnings", "GET", "/api/indices/<name>/options/chain?expiry=", "Index options chain (provider=upstox for Indian indices, default Yahoo)"),
        ("Earnings", "POST", "/api/indices/<name>/options/chain/refresh", "Refresh index options chain"),
        ("Dividends", "GET", "/api/stocks/<symbol>/dividend", "Next ex-dividend date (cached)"),
        ("Dividends", "POST", "/api/stocks/<symbol>/dividend/refresh", "Refresh dividend for one symbol"),
        ("Dividends", "POST", "/api/dividends/refresh?market=", "Bulk dividend refresh"),
        ("Dividends", "GET", "/api/dividends/upcoming?days=", "Upcoming ex-dates calendar"),
        ("News", "GET", "/api/stocks/<symbol>/news", "Cached headlines + keyword sentiment"),
        ("News", "POST", "/api/stocks/<symbol>/news/refresh", "Refresh headlines"),
        ("News", "GET", "/api/trending-news?days=", "Symbols ranked by recent headline mentions"),
        ("News", "POST", "/api/news/refresh-all", "Refresh headlines for all symbols"),
        ("Account", "GET", "/api/account/settings", "User settings"),
        ("Planner", "GET", "/api/planner/sip", "SIP growth projection"),
        ("Planner", "GET", "/api/planner/goal", "Required monthly SIP for a target"),
        ("Account", "GET", "/api/account/audit-log", "Security audit trail (own actions)"),
        ("Workspaces", "GET/POST", "/api/workspaces", "List / create workspaces"),
        ("Workspaces", "GET", "/api/workspaces/<int:ws_id>", "Workspace detail + members"),
        ("Workspaces", "POST", "/api/workspaces/<int:ws_id>/invites", "Invite a member (admin)"),
        ("Workspaces", "POST", "/api/workspaces/accept", "Accept a workspace invite"),
        ("Workspaces", "PATCH/DELETE", "/api/workspaces/<int:ws_id>/members/<int:member_id>", "Change role / remove member (admin)"),
        ("Account", "GET", "/api/account/audit-chain?action=&before_id=&limit=", "Tamper-evident hash-chained audit entries (own entries, paginated)"),
        ("Account", "GET", "/api/account/audit-chain/verify", "Verify the audit hash chain (reports first bad entry)"),
        ("Account", "GET", "/api/i18n", "Translation catalogue + display currency for the current user"),
        ("Notifications", "GET", "/api/push/vapid-public-key", "Web-push VAPID public key + configured flag"),
        ("Notifications", "POST", "/api/push/subscribe", "Register a Web Push subscription"),
        ("Notifications", "DELETE", "/api/push/subscribe", "Remove a Web Push subscription"),
        ("Account", "POST", "/api/account/password", "Change password (revokes other sessions)"),
        ("Account", "POST", "/api/account/revoke-sessions", "Revoke all browser sessions"),
        ("Account", "DELETE", "/api/account", "Delete account + all its data (password confirmed)"),
        ("Account", "PUT", "/api/account/settings", "Update settings (validated)"),
        ("Account", "GET/POST", "/api/account/api-keys", "List / create API keys (plain key shown once)"),
        ("Account", "DELETE", "/api/account/api-keys/<int:kid>", "Revoke API key"),
        ("Account", "POST", "/api/account/api-keys/<int:kid>/rotate", "Rotate API key (old key invalidated immediately, new key shown once)"),
        ("Screener", "GET/POST", "/api/screener/presets", "List / save named screener presets"),
        ("Screener", "DELETE", "/api/screener/presets/<int:preset_id>", "Delete preset"),
        ("Market", "GET", "/api/stocks/<symbol>/correlated-peers", "Most-correlated peers"),
        ("Fundamentals", "GET", "/api/stocks/<symbol>/peer-comparison?limit=", "Sector + market-cap-band peer comparison"),
        ("Fundamentals", "GET", "/api/stocks/<symbol>/segments?refresh=", "Cached segment revenue breakdown (24h TTL)"),
        ("Market", "GET", "/api/docs.json", "This endpoint inventory as JSON"),
        ("Account", "GET", "/api/export", "Download all your data as JSON"),
        ("Account", "POST", "/api/import", "Import exported JSON (invalid entries skipped)"),
        ("Account", "GET", "/api/data-quality", "Per-symbol source/history/cache freshness"),
        ("Account", "GET", "/api/backups", "List DB backups"),
        ("Account", "POST", "/api/backups", "Create a backup now"),
        ("Account", "GET", "/api/backups/<name>", "Download a backup file"),
        ("Account", "POST", "/api/backups/restore", "Restore a backup (safety snapshot first)"),
        ("Account", "POST", "/api/backups/restore/upload", "Restore from an uploaded .db file"),
        ("Portfolio", "GET", "/api/portfolio/health", "Diversification health (HHI, effective positions)"),
        ("Portfolio", "GET", "/api/portfolio/dividend-income", "Estimated dividend income + upcoming ex-dates"),
        ("Portfolio", "GET", "/api/portfolio/diversification", "Avg pairwise correlation + diversification benefit"),
    ]

    @app.get("/api/docs.json")
    def api_docs_json():
        return jsonify([{"group": g, "method": m, "path": p, "description": d}
                        for g, m, p, d in ENDPOINTS])

    @app.get("/api-docs")
    def api_docs_page():
        return render_template("api_docs.html")

    @app.post("/api/account/password")
    def api_password_change():
        data = request.get_json(silent=True) or {}
        uid = current_user_id()
        user = store.get_user_by_name(session.get("username", "")) \
            if "user_id" in session else store.get_user(uid)
        if user is None:
            return jsonify(error="Login required"), 401
        if not verify_password(str(data.get("current_password", "")),
                               user["password_hash"]):
            return jsonify(error="Current password is incorrect"), 400
        new = str(data.get("new_password", ""))
        if len(new) < 8:
            return jsonify(error="New password must be at least 8 characters"), 400
        store.set_password(uid, hash_password(new))
        session["sv"] = store.bump_session_version(uid)  # other sessions die
        audit("password_changed")
        return jsonify(ok=True)

    @app.post("/api/account/revoke-sessions")
    def api_revoke_sessions():
        uid = current_user_id()
        if not uid:
            return jsonify(error="Login required"), 401
        session["sv"] = store.bump_session_version(uid)
        audit("sessions_revoked")
        return jsonify(ok=True)

    @app.delete("/api/account")
    def api_account_delete():
        data = request.get_json(silent=True) or {}
        uid = current_user_id()
        user = store.get_user(uid)
        if user is None:
            return jsonify(error="Login required"), 401
        full = store.get_user_by_name(user["username"])
        if not verify_password(str(data.get("password", "")), full["password_hash"]):
            return jsonify(error="Password is incorrect"), 400
        store.delete_user(uid)
        session.clear()
        return jsonify(deleted=True)

    # -- API: planner ---------------------------------------------------------------
    def _planner_params():
        try:
            annual = float(request.args.get("annual_return_pct", 12))
            years = float(request.args.get("years", 10))
            initial = float(request.args.get("initial", 0))
        except ValueError:
            return None
        if not (-20 <= annual <= 50 and 0 < years <= 40 and initial >= 0):
            return None
        return annual, years, initial

    @app.get("/api/planner/sip")
    def api_planner_sip():
        parsed = _planner_params()
        if parsed is None:
            return jsonify(error="annual_return_pct -20..50, years 0..40, initial >= 0 required"), 400
        try:
            monthly = float(request.args.get("monthly", 0))
        except ValueError:
            return jsonify(error="monthly must be a number"), 400
        if monthly < 0:
            return jsonify(error="monthly must be >= 0"), 400
        annual, years, initial = parsed
        try:
            step_up = float(request.args.get("step_up_pct", 0))
        except ValueError:
            return jsonify(error="step_up_pct must be a number"), 400
        if not -10 <= step_up <= 50:
            return jsonify(error="step_up_pct must be between -10 and 50"), 400
        return jsonify(sip_projection(monthly, annual, years, initial,
                                      step_up_pct=step_up))

    @app.get("/api/planner/goal")
    def api_planner_goal():
        parsed = _planner_params()
        if parsed is None:
            return jsonify(error="annual_return_pct -20..50, years 0..40, initial >= 0 required"), 400
        try:
            target = float(request.args.get("target", 0))
            step_up = float(request.args.get("step_up_pct", 0))
            inflation = float(request.args.get("inflation_pct", 0))
        except ValueError:
            return jsonify(error="target/step_up_pct/inflation_pct must be numbers"), 400
        if target <= 0:
            return jsonify(error="target must be > 0"), 400
        if not -10 <= step_up <= 50 or not -5 <= inflation <= 20:
            return jsonify(error="step_up_pct -10..50 and inflation_pct -5..20 required"), 400
        annual, years, initial = parsed
        return jsonify(required_sip(target, annual, years, initial,
                                    step_up_pct=step_up, inflation_pct=inflation))

    @app.get("/planner")
    def planner_page():
        return render_template("planner.html")

    @app.get("/offline")
    def offline_page():
        return render_template("offline.html")

    @app.get("/sw.js")
    def service_worker():
        from flask import send_from_directory

        resp = send_from_directory(app.static_folder, "sw.js",
                                   mimetype="application/javascript")
        resp.headers["Service-Worker-Allowed"] = "/"
        return resp

    @app.get("/api/earnings/upcoming")
    def api_earnings_upcoming():
        try:
            days = int(request.args.get("days", 30))
        except ValueError:
            return jsonify(error="days must be a number"), 400
        if days < 0:
            return jsonify(error="days must be >= 0"), 400
        rows = []
        for sym in earnings_data:
            row, d = earnings_days(sym)
            if d is None or not (0 <= d <= days):
                continue
            q = market.get(sym)
            try:
                streak = surprise_streak(fundamentals_cache.earnings_surprises(sym))
            except Exception:
                streak = 0
            rows.append({
                "symbol": sym, "name": q["name"] if q else "",
                "country": q["country"] if q else "",
                "next_date": (row or {}).get("next_earnings_date"),
                "days_to": d, "eps_estimate": (row or {}).get("eps_estimate"),
                "eps_surprise_streak": streak,
                "last_surprise_pct": (row or {}).get("last_surprise_pct"),
            })
        rows.sort(key=lambda r: r["days_to"])
        return jsonify(days=days, upcoming=rows)

    @app.get("/api/compare")
    def api_compare():
        raw = request.args.get("symbols", "")
        symbols = []
        for part in raw.split(","):
            s = part.strip().upper()
            if s and s not in symbols:
                symbols.append(s)
        if not symbols or len(symbols) > 6:
            return jsonify(error="Provide 1-6 comma-separated symbols"), 400
        if any(not market.has(s) for s in symbols):
            return jsonify(error="Unknown symbol in list"), 400
        range_name = request.args.get("range", "6M").upper()
        from market import RANGES
        if range_name not in RANGES or range_name == "1D":
            return jsonify(error=f"range must be one of {[r for r in RANGES if r != '1D']}"), 400
        return jsonify(**compare_series(market, symbols, range_name))

    @app.get("/compare")
    def compare_page():
        return render_template("compare.html")

    # -- API: backups -------------------------------------------------------------
    def _backups_dir():
        return Path(os.environ.get("STOCK_BACKUP_DIR", "backups"))

    @app.get("/api/backups")
    def api_backups_list():
        outdir = _backups_dir()
        files = sorted(outdir.glob("stock-*.db"), key=lambda p: p.stat().st_mtime,
                       reverse=True) if outdir.exists() else []
        return jsonify([{
            "name": p.name, "size_bytes": p.stat().st_size,
            "created_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
        } for p in files])

    @app.post("/api/backups")
    def api_backups_create():
        try:
            dest = _write_backup_file()
        except Exception as exc:
            return jsonify(error=f"Backup failed: {exc}"), 500
        st = dest.stat()
        audit("backup_created", dest.name)
        return jsonify(name=dest.name, size_bytes=st.st_size,
                       created_at=datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")), 201

    @app.get("/api/backups/<name>")
    def api_backups_download(name):
        from flask import send_from_directory

        outdir = _backups_dir()
        if Path(name).name != name or not name.startswith("stock-") \
                or not name.endswith(".db") or not (outdir / name).exists():
            return jsonify(error="Unknown backup"), 404
        return send_from_directory(outdir, name, as_attachment=True)

    def _perform_restore(src, display_name):
        """Integrity-check, safety-snapshot, copy over, reload caches.
        Returns the safety backup Path. Raises ValueError (bad file),
        RuntimeError (busy / safety failed)."""
        if _backup_state["running"]:
            raise RuntimeError("A backup is already running")
        try:
            conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
            try:
                ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                conn.close()
        except Exception:
            raise ValueError("Backup file is not a readable SQLite database")
        if ok != "ok":
            raise ValueError("Backup integrity check failed")
        safety = _write_backup_file()  # safety snapshot of pre-restore state
        shutil.copyfile(src, db_path)
        fund_data.clear(); fund_data.update(fundamentals_cache.load_all())
        earnings_data.clear(); earnings_data.update(fundamentals_cache.load_all_earnings())
        dividends_data.clear(); dividends_data.update(fundamentals_cache.load_all_dividends())
        news_data.clear(); news_data.update(fundamentals_cache.load_all_news())
        for cache in (_pred_cache, _sector_cache, _rel_acc_cache, _corr_cache,
                      _cal_cache, _earn_cov_cache, _earn_react_cache,
                      _leader_cache, _breadth_cache, _peer_cache, _model_acc_cache):
            cache.clear()
        _index_cache.update(at=0.0, data=[])
        _prediction_mod._PREDICT_CACHE.clear()
        _prediction_mod._MC_CACHE.clear()
        audit("backup_restored", display_name)
        return safety

    @app.post("/api/backups/restore")
    def api_backup_restore():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", ""))
        outdir = _backups_dir()
        src = outdir / name
        if Path(name).name != name or not name.startswith("stock-") \
                or not name.endswith(".db") or not src.exists():
            return jsonify(error="Unknown backup"), 404
        try:
            safety = _perform_restore(src, name)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(restored=name, safety_backup=safety.name)

    @app.post("/api/backups/restore/upload")
    def api_backup_restore_upload():
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            return jsonify(error="file field is required"), 400
        data = upload.read()
        if len(data) > 50 * 1024 * 1024:
            return jsonify(error="Backup file too large (max 50MB)"), 413
        outdir = _backups_dir()
        outdir.mkdir(parents=True, exist_ok=True)
        stored = outdir / f"stock-upload-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
        stored.write_bytes(data)
        try:
            safety = _perform_restore(stored, stored.name)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(restored=stored.name, safety_backup=safety.name)

    @app.get("/api/stocks/<symbol>/prediction-history")
    def api_prediction_history(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        rows = [r for r in store.prediction_log(user_id=current_user_id())
                if r["symbol"] == symbol.upper()]
        return jsonify(symbol=symbol.upper(), horizon_days=horizon,
                       history=prediction_history_rows(rows, horizon))

    # -- API: fundamental-value alerts ---------------------------------------------------
    @app.get("/api/fundamental-alerts")
    def api_fund_alerts():
        return jsonify(store.fund_alerts(current_user_id()))

    @app.post("/api/fundamental-alerts")
    def api_fund_alert_create():
        data = request.get_json(silent=True) or {}
        symbol = str(data.get("symbol", "")).upper()
        metric = str(data.get("metric", "")).lower()
        direction = str(data.get("direction", "")).lower()
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        _ranges = {"pe": None, "target_upside": None, "recommendation": (1, 5),
                   "rsi": (0, 100),
                   "mtf_score": (-3, 3), "news_sentiment": (-1, 1),
                   "iv_percentile": (0, 100)}
        if metric not in _ranges:
            return jsonify(error="metric must be one of " + ", ".join(_ranges)), 400
        if direction not in ("above", "below"):
            return jsonify(error="direction must be above or below"), 400
        try:
            threshold = float(data["threshold"])
        except (KeyError, TypeError, ValueError):
            return jsonify(error="threshold (number) is required"), 400
        _rng = _ranges[metric]
        if _rng is not None and not _rng[0] <= threshold <= _rng[1]:
            return jsonify(error=f"threshold for {metric} must be between {_rng[0]} and {_rng[1]}"), 400
        row = store.create_fund_alert(
            current_user_id(), symbol, metric, threshold, direction,
            last_value=fundamental_metric(symbol, metric))
        return jsonify(row), 201

    @app.delete("/api/fundamental-alerts/<int:fid>")
    def api_fund_alert_delete(fid):
        row = store.fund_alert(fid)
        if row is None or row["user_id"] != current_user_id():
            return jsonify(error="Unknown fundamental alert"), 404
        store.delete_fund_alert(fid, current_user_id())
        return jsonify(id=fid, removed=True)

    # -- API: formula alerts -------------------------------------------------------------
    @app.get("/api/formula-alerts")
    def api_formula_alerts():
        return jsonify(store.formula_alerts(current_user_id()))

    @app.post("/api/formula-alerts")
    def api_formula_alert_create():
        data = request.get_json(silent=True) or {}
        symbol = str(data.get("symbol", "")).upper()
        formula = str(data.get("formula", "")).strip()
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        if not formula or len(formula) > 500:
            return jsonify(error="formula (1..500 chars) is required"), 400
        try:
            last_value = formula_metric(symbol, formula)
        except ValueError as exc:
            return jsonify(error=f"Invalid formula: {exc}"), 400
        row = store.create_formula_alert(current_user_id(), symbol, formula,
                                         last_value=last_value)
        return jsonify(row), 201

    @app.delete("/api/formula-alerts/<int:fid>")
    def api_formula_alert_delete(fid):
        row = store.formula_alert(fid)
        if row is None or row["user_id"] != current_user_id():
            return jsonify(error="Unknown formula alert"), 404
        store.delete_formula_alert(fid, current_user_id())
        return jsonify(id=fid, removed=True)

    # -- API: strategy signals alerts --------------------------------------------------
    def _strategy_latest_trade(sym, entry_expr, exit_expr):
        dated = (market.dated_closes(sym) or [])[-400:]
        res = custom_strategy(dated, entry_expr, exit_expr, fee_pct=0.1)
        trades = res.get("trades") or []
        return trades[-1] if trades else None

    def evaluate_strategy_alerts(uid):
        """Fire a notification when a strategy alert's backtest produces a
        trade newer than the last one recorded (seeded at creation)."""
        fired = []
        for row in store.strategy_alerts(uid, active_only=True):
            try:
                last = _strategy_latest_trade(row["symbol"], row["entry_expr"],
                                              row["exit_expr"])
            except (ValueError, TypeError):
                continue
            if not last:
                continue
            signal = "buy" if last["action"] == "buy" else "sell"
            if (row.get("last_trade_date") or "") < last["date"]:
                store.add_notification(
                    uid, "strategy_alert",
                    f"{row['symbol']} strategy {signal} signal",
                    body=f"Custom strategy signal at {last['date']} "
                         f"({last.get('price')}). Entry: {row['entry_expr'][:120]}",
                    link=f"/stock/{row['symbol']}")
                store.strategy_alert_update(row["id"], triggered=True)
                fired.append(row["id"])
            store.strategy_alert_update(row["id"], last_signal=signal,
                                        last_trade_date=last["date"])
        return fired

    _strat_alert_state = {"running": False, "at": 0.0}

    def maybe_check_strategy_alerts(force=False, threaded=False):
        """Hourly background evaluation (also evaluated on list read)."""
        if _strat_alert_state["running"]:
            return False
        now = time.time()
        if not force and now - _strat_alert_state["at"] < 3600:
            return False
        _strat_alert_state["at"] = now

        def work():
            try:
                for uid in {r["user_id"] for r in store.all_active_strategy_alerts()}:
                    evaluate_strategy_alerts(uid)
            except Exception:
                pass
            finally:
                _strat_alert_state["running"] = False

        if threaded:
            _strat_alert_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    app.config["CHECK_STRATEGY_ALERTS"] = maybe_check_strategy_alerts

    @app.get("/api/strategy-alerts")
    def api_strategy_alerts():
        evaluate_strategy_alerts(current_user_id())
        return jsonify(store.strategy_alerts(current_user_id()))

    @app.post("/api/strategy-alerts")
    def api_strategy_alert_create():
        data = request.get_json(silent=True) or {}
        symbol = str(data.get("symbol", "")).upper()
        entry_expr = str(data.get("entry") or data.get("entry_expr", "")).strip()
        exit_expr = str(data.get("exit") or data.get("exit_expr", "")).strip()
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        if not entry_expr or len(entry_expr) > 2000 or len(exit_expr) > 2000:
            return jsonify(error="entry (1..2000 chars) is required"), 400
        try:
            last = _strategy_latest_trade(symbol, entry_expr, exit_expr)
        except ValueError as exc:
            return jsonify(error=f"Invalid strategy: {exc}"), 400
        row = store.create_strategy_alert(
            current_user_id(), symbol, entry_expr, exit_expr,
            last_signal=("buy" if last and last["action"] == "buy" else
                         "sell" if last else None),
            last_trade_date=last["date"] if last else None)
        return jsonify(row), 201

    @app.delete("/api/strategy-alerts/<int:sid>")
    def api_strategy_alert_delete(sid):
        row = store.strategy_alert(sid)
        if row is None or row["user_id"] != current_user_id():
            return jsonify(error="Unknown strategy alert"), 404
        store.delete_strategy_alert(sid, current_user_id())
        return jsonify(id=sid, removed=True)

    # -- API: saved chart layouts -----------------------------------------------------
    @app.get("/api/layouts")
    def api_layouts():
        return jsonify(store.layouts(current_user_id()))

    @app.post("/api/layouts")
    def api_layout_create():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        params = data.get("params")
        if not name or len(name) > 80:
            return jsonify(error="name (1..80 chars) is required"), 400
        if not isinstance(params, dict):
            return jsonify(error="params (object) is required"), 400
        return jsonify(store.save_layout(current_user_id(), name, params)), 201

    @app.delete("/api/layouts/<int:lid>")
    def api_layout_delete(lid):
        row = store.layout(lid)
        if row is None or row["user_id"] != current_user_id():
            return jsonify(error="Unknown layout"), 404
        store.delete_layout(lid, current_user_id())
        return jsonify(id=lid, removed=True)

    # -- API: BYOK broker credentials + live quotes ---------------------------------
    def _broker_creds(uid, provider):
        from brokerdata import BrokerError, decrypt_secret

        row = store.broker_cred(uid, provider)
        if row is None:
            if provider == "upstox":
                from brokerdata import BrokerAuthError
                raise BrokerAuthError("upstox: connect in Settings")
            raise BrokerError(f"{provider} credentials not configured")
        return {
            "api_key": decrypt_secret(row.get("api_key_enc"), app.secret_key),
            "access_token": decrypt_secret(row.get("access_token_enc"), app.secret_key),
            "client_id": row.get("client_id") or "",
            "security_ids": (row.get("extra") or {}).get("security_ids") or {},
        }

    def _broker_list(uid):
        from brokerdata import PROVIDERS, mask

        configured = {r["provider"]: r for r in store.broker_creds(uid)}
        out = []
        for p in PROVIDERS:
            row = configured.get(p)
            out.append({
                "provider": p, "configured": row is not None,
                "api_key_masked": mask(_broker_creds(uid, p)["api_key"]) if row else None,
                "client_id": (row or {}).get("client_id") or "",
                "updated_at": (row or {}).get("updated_at"),
            })
        return out

    @app.get("/api/broker-credentials")
    def api_broker_credentials():
        return jsonify(_broker_list(current_user_id()))

    @app.put("/api/broker-credentials")
    def api_broker_credential_save():
        from brokerdata import PROVIDERS, encrypt_secret

        data = request.get_json(silent=True) or {}
        provider = str(data.get("provider", "")).lower()
        if provider not in PROVIDERS:
            return jsonify(error="provider must be one of " + ", ".join(PROVIDERS)), 400
        sec_ids = data.get("security_ids")
        if sec_ids is not None and not isinstance(sec_ids, dict):
            return jsonify(error="security_ids must be an object map"), 400
        if provider == "upstox":
            if not isinstance(data.get("access_token"), str) or not data["access_token"].strip():
                return jsonify(error="Upstox access token is required"), 400
            _stop_upstox_stream(current_user_id())
        row = store.save_broker_cred(
            current_user_id(), provider,
            encrypt_secret(data.get("api_key") or "", app.secret_key),
            encrypt_secret(data.get("access_token") or "", app.secret_key),
            client_id=str(data.get("client_id") or ""),
            extra={"security_ids": sec_ids or {}})
        return jsonify(provider=row["provider"], configured=True)

    @app.delete("/api/broker-credentials/<provider>")
    def api_broker_credential_delete(provider):
        if provider.lower() == "upstox":
            _stop_upstox_stream(current_user_id())
        store.delete_broker_cred(current_user_id(), provider.lower())
        return jsonify(provider=provider.lower(), removed=True)

    @app.get("/api/broker-quote")
    def api_broker_quote():
        from brokerdata import BrokerError, DEFAULT_TEST_SYMBOL, fetch_quote

        provider = (request.args.get("provider") or "").lower()
        symbol = (request.args.get("symbol") or "").upper()
        if not provider:
            configured = [r["provider"] for r in _broker_list(current_user_id())
                          if r["configured"]]
            if not configured:
                return jsonify(configured=False)
            provider = configured[0]
        if not symbol:
            symbol = DEFAULT_TEST_SYMBOL.get(provider, "AAPL")
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 404
        try:
            creds = _broker_creds(current_user_id(), provider)
            fetcher = broker_fetcher or fetch_quote
            q = fetcher(provider, symbol, creds,
                        currency=market.get(symbol)["currency"])
        except BrokerError as exc:
            return jsonify(error=str(exc)), 502
        except Exception:
            return jsonify(error="Broker quote request failed"), 502
        return jsonify(configured=True, **q)

    @app.post("/api/broker-credentials/test")
    def api_broker_credential_test():
        from brokerdata import BrokerError, DEFAULT_TEST_SYMBOL, fetch_quote

        data = request.get_json(silent=True) or {}
        provider = str(data.get("provider", "")).lower()
        symbol = str(data.get("symbol", "")).upper() or DEFAULT_TEST_SYMBOL.get(provider, "AAPL")
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        try:
            creds = _broker_creds(current_user_id(), provider)
            fetcher = broker_fetcher or fetch_quote
            q = fetcher(provider, symbol, creds,
                        currency=market.get(symbol)["currency"])
        except BrokerError as exc:
            return jsonify(error=str(exc)), 502
        except Exception:
            return jsonify(error="Broker quote request failed"), 502
        return jsonify(ok=True, **q)

    def _upstox_oauth_config():
        return (app.config.get("UPSTOX_CLIENT_ID") or os.environ.get("UPSTOX_CLIENT_ID"),
                app.config.get("UPSTOX_CLIENT_SECRET") or os.environ.get("UPSTOX_CLIENT_SECRET"),
                app.config.get("UPSTOX_REDIRECT_URI") or os.environ.get("UPSTOX_REDIRECT_URI")
                or url_for("api_upstox_callback", _external=True))

    def _stop_upstox_stream(uid):
        state = _upstox_streams.pop(uid, None)
        if state:
            state["running"] = state["connected"] = False
            try:
                state["stream"].close()
            except Exception:
                pass

    @app.get("/api/brokers/upstox/connect")
    def api_upstox_connect():
        from brokerdata import BrokerError, upstox_authorization_url
        client_id, client_secret, redirect_uri = _upstox_oauth_config()
        if not client_id or not client_secret:
            return jsonify(error="Upstox OAuth is not configured on the server"), 503
        if getattr(g, "api_key_id", None):
            return jsonify(error="Use a signed-in browser session for OAuth"), 400
        state = secrets.token_urlsafe(24)
        session["upstox_oauth_state"] = {"nonce": state, "uid": current_user_id(),
                                         "created": time.time(), "redirect_uri": redirect_uri}
        try:
            return jsonify(url=upstox_authorization_url(client_id, redirect_uri, state))
        except BrokerError as exc:
            return jsonify(error=str(exc)), 503

    @app.get("/api/brokers/upstox/callback")
    def api_upstox_callback():
        from brokerdata import (BrokerError, exchange_upstox_code, encrypt_secret,
                                upstox_token_expiry)
        state = request.args.get("state")
        saved = session.pop("upstox_oauth_state", None)
        if (not isinstance(saved, dict) or not state
                or not hmac.compare_digest(state, saved["nonce"])
                or saved["uid"] != current_user_id()
                or not 0 <= time.time() - saved["created"] <= 600):
            return jsonify(error="invalid or expired OAuth state; reconnect in Settings"), 400
        if request.args.get("error") or not request.args.get("code"):
            return redirect(url_for("settings_page", upstox="cancelled"))
        client_id, client_secret, _ = _upstox_oauth_config()
        try:
            token = exchange_upstox_code(request.args["code"], client_id, client_secret,
                                         saved["redirect_uri"])
            _stop_upstox_stream(current_user_id())
            store.save_broker_cred(current_user_id(), "upstox", "",
                                   encrypt_secret(token["access_token"], app.secret_key),
                                   extra={"expires_at": upstox_token_expiry()})
        except BrokerError:
            return redirect(url_for("settings_page", upstox="failed"))
        return redirect(url_for("settings_page", upstox="connected"))

    @app.get("/api/brokers/upstox/status")
    def api_upstox_status():
        from brokerdata import decrypt_secret
        row = store.broker_cred(current_user_id(), "upstox")
        expires = ((row or {}).get("extra") or {}).get("expires_at")
        expired = False
        if expires:
            try:
                expired = datetime.fromisoformat(expires) <= datetime.now(ZoneInfo("Asia/Kolkata"))
            except (TypeError, ValueError):
                expires = None  # old/manual token; validate against provider
        connected = bool(row and decrypt_secret(row.get("access_token_enc"), app.secret_key)
                         and not expired)
        client_id, client_secret, _ = _upstox_oauth_config()
        return jsonify(provider="upstox", connected=connected, configured=bool(row),
                       oauth_available=bool(client_id and client_secret), expired=expired,
                       updated_at=(row or {}).get("updated_at"), expires_at=expires)

    @app.post("/api/brokers/upstox/disconnect")
    def api_upstox_disconnect():
        _stop_upstox_stream(current_user_id())
        session.pop("upstox_oauth_state", None)
        store.delete_broker_cred(current_user_id(), "upstox")
        return jsonify(provider="upstox", connected=False)

    def _upstox_error(exc):
        from brokerdata import BrokerInputError, BrokerAuthError
        status = 400 if isinstance(exc, BrokerInputError) else (
            401 if isinstance(exc, BrokerAuthError) else 502)
        return jsonify(error=str(exc)), status

    def _upstox_call_json(kind, fn):
        from brokerdata import BrokerError
        try:
            creds = _broker_creds(current_user_id(), "upstox")
            return jsonify(**fn(creds))
        except BrokerError as exc:
            return _upstox_error(exc)
        except Exception:
            return jsonify(error="Upstox request failed"), 502

    @app.get("/api/brokers/upstox/profile")
    def api_upstox_profile():
        from brokerdata import fetch_upstox_profile
        return _upstox_call_json("profile", fetch_upstox_profile)

    @app.get("/api/brokers/upstox/holdings")
    def api_upstox_holdings():
        from brokerdata import fetch_upstox_holdings
        return _upstox_call_json("holdings", fetch_upstox_holdings)

    @app.get("/api/brokers/upstox/positions")
    def api_upstox_positions():
        from brokerdata import fetch_upstox_positions
        return _upstox_call_json("positions", fetch_upstox_positions)

    @app.get("/api/brokers/upstox/orders")
    def api_upstox_orders():
        from brokerdata import fetch_upstox_orders
        return _upstox_call_json("orders", fetch_upstox_orders)

    @app.get("/api/brokers/upstox/candles")
    def api_upstox_candles():
        from brokerdata import fetch_upstox_candles, resolve_upstox_key
        instrument = request.args.get("instrument_key") or request.args.get("symbol")
        if not instrument:
            return jsonify(error="instrument_key or symbol is required"), 400
        def candles(creds):
            key = resolve_upstox_key(instrument, creds)
            return fetch_upstox_candles(
                key, interval=request.args.get("interval", "1minute"),
                to_date=request.args.get("to"), from_date=request.args.get("from"),
                access_token=creds["access_token"], intraday=request.args.get("intraday") == "1")
        return _upstox_call_json("candles", candles)

    @app.post("/api/brokers/upstox/stream")
    def api_upstox_stream_start():
        from brokerdata import BrokerError, UpstoxStream, resolve_upstox_key
        data = request.get_json(silent=True) or {}
        symbols = data.get("symbols") or []
        if not isinstance(symbols, list) or not symbols or len(symbols) > 100:
            return jsonify(error="symbols must be a non-empty list of at most 100 items"), 400
        if any(not isinstance(x, str) or not x.strip() for x in symbols):
            return jsonify(error="symbols must contain non-empty strings"), 400
        uid = current_user_id()
        try:
            creds = _broker_creds(uid, "upstox")
            keys = list(dict.fromkeys(resolve_upstox_key(x, creds) for x in symbols))
            _stop_upstox_stream(uid)
            state = {"symbols": keys, "connected": False, "running": True,
                     "last_message_at": None, "last_error": None, "latest": {}}

            def on_message(payload):
                if _upstox_streams.get(uid) is not state:
                    return
                state["connected"] = True
                state["last_message_at"] = datetime.now(ZoneInfo("UTC")).isoformat()
                state["latest"] = payload if isinstance(payload, dict) else {"raw": str(payload)}
                _publish_event({"type": "upstox_quote", "provider": "upstox",
                                "data": state["latest"]}, user_id=uid)

            def on_error(_error):
                state["connected"] = state["running"] = False
                state["last_error"] = "Upstox stream failed; reconnect or restart"

            def on_close(*_args):
                state["connected"] = state["running"] = False

            stream = UpstoxStream(creds["access_token"], on_message, on_error, on_close)
            state["stream"] = stream
            _upstox_streams[uid] = state

            def run_stream():
                try:
                    stream.start(keys)
                except Exception as exc:  # noqa: BLE001 - background provider boundary
                    on_error(exc)

            threading.Thread(target=run_stream, daemon=True).start()
            return jsonify(started=True, symbols=keys)
        except BrokerError as exc:
            return _upstox_error(exc)
        except Exception:
            return jsonify(error="Upstox stream could not start"), 502

    @app.get("/api/brokers/upstox/stream")
    def api_upstox_stream_status():
        state = _upstox_streams.get(current_user_id())
        if not state:
            return jsonify(running=False, connected=False, symbols=[])
        return jsonify(running=state["running"], connected=state["connected"],
                       symbols=state["symbols"],
                       last_message_at=state["last_message_at"],
                       last_error=state["last_error"], latest=state["latest"])

    @app.delete("/api/brokers/upstox/stream")
    def api_upstox_stream_stop():
        _stop_upstox_stream(current_user_id())
        return jsonify(stopped=True)

    @app.post("/api/data/bhavcopy")
    def api_bhavcopy_import():
        data = request.get_json(silent=True) or {}
        date_iso = str(data.get("date") or datetime.now().date().isoformat())[:10]
        try:
            datetime.strptime(date_iso, "%Y-%m-%d")
        except ValueError:
            return jsonify(error="date must be YYYY-MM-DD"), 400
        try:
            result = _run_bhavcopy_import(date_iso)
        except Exception as exc:  # noqa: BLE001 - provider/network surface
            return jsonify(error=f"Bhavcopy import failed: {exc}"), 502
        return jsonify(**result)

    # -- API: options-implied move ---------------------------------------------------------
    @app.get("/api/stocks/<symbol>/options")
    def api_options(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        row = options_data.get(symbol.upper())
        return jsonify(symbol=symbol.upper(),
                       options=row, cached=bool(row))

    @app.get("/api/stocks/<symbol>/options/iv-history")
    def api_options_iv_history(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        history = fundamentals_cache.iv_history(symbol.upper())
        return jsonify(symbol=symbol.upper(), history=history,
                       stats=iv_stats(history))

    def _fetch_chain_raw(symbol, expiry=None):
        """Fetch one expiry's chain without touching the chain cache."""
        fetcher = options_chain_fetcher or _fetch_options_chain_yahoo
        try:
            data = fetcher({symbol: market.get(symbol)["currency"]},
                           expiry=expiry) or {}
        except TypeError:
            data = fetcher({symbol: market.get(symbol)["currency"]}) or {}
        return data.get(symbol.upper())

    @app.get("/api/stocks/<symbol>/options/iv-surface")
    def api_options_iv_surface(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        try:
            n_exp = int(request.args.get("expiries", 3))
        except (TypeError, ValueError):
            return jsonify(error="expiries must be a number"), 400
        if not 1 <= n_exp <= 4:
            return jsonify(error="expiries must be between 1 and 4"), 400
        first = _fetch_chain_raw(sym)
        if not first:
            return jsonify(error="Options chain unavailable from provider"), 502
        expiries = list(first.get("expiries") or [first.get("expiry")])[:n_exp]
        surface = []
        for exp in expiries:
            row = first if exp == first.get("expiry") else _fetch_chain_raw(sym, exp)
            if not row:
                continue
            calls = {r["strike"]: r.get("implied_volatility_pct") for r in row.get("calls") or []}
            puts = {r["strike"]: r.get("implied_volatility_pct") for r in row.get("puts") or []}
            points = [{"strike": k, "call_iv_pct": calls.get(k),
                       "put_iv_pct": puts.get(k)}
                      for k in sorted(set(calls) | set(puts))
                      if calls.get(k) is not None or puts.get(k) is not None]
            try:
                days = max(0, (datetime.strptime(str(exp), "%Y-%m-%d").date()
                               - datetime.now().date()).days)
            except Exception:
                days = None
            surface.append({"expiry": str(exp), "days_to_expiry": days,
                            "current_price": row.get("current_price"),
                            "points": points})
        return jsonify(symbol=sym, surface=surface)

    @app.post("/api/stocks/<symbol>/options/refresh")
    def api_options_refresh(symbol):
        if not market.has(symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        if refresh_options(symbol.upper()) is None:
            return jsonify(error="Options data unavailable from provider"), 502
        return jsonify(symbol=symbol.upper(),
                       options=options_data[symbol.upper()], cached=True)

    @app.get("/api/options/oi-history")
    def api_options_oi_history():
        sym = (request.args.get("symbol") or "").strip().upper()
        if not sym:
            return jsonify(error="symbol is required"), 400
        if not market.get(sym):
            return jsonify(error=f"Unknown symbol: {sym}"), 404
        try:
            days = int(request.args.get("days", 30) or 30)
        except (TypeError, ValueError):
            return jsonify(error="days must be an integer"), 400
        if not 1 <= days <= 365:
            return jsonify(error="days must be between 1 and 365"), 400
        expiry = request.args.get("expiry") or None
        return jsonify(fundamentals_cache.oi_history(sym, days=days, expiry=expiry))

    @app.post("/api/options/refresh-all")
    def api_options_refresh_all():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        updated = 0
        for q in market.list_all(market=market_filter):
            if refresh_options(q["symbol"]) is not None:
                updated += 1
        return jsonify(updated_symbols=updated, market=market_filter)

    @app.get("/api/market-status")
    def api_market_status():
        return jsonify(markets=market_status(),
                       generated_at=datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"))

    @app.get("/api/prediction-accuracy/maturing")
    def api_maturing():
        try:
            within = int(request.args.get("days", 30))
        except ValueError:
            return jsonify(error="days must be a number"), 400
        if within < 0:
            return jsonify(error="days must be >= 0"), 400
        uid = current_user_id()
        rows = store.prediction_log(user_id=uid)
        symbols = sorted({r["symbol"] for r in rows})
        dated = {s: market.dated_closes(s) for s in symbols}
        return jsonify(**maturing_schedule(rows, dated, within_days=within))

    @app.get("/api/stream")
    def api_stream():
        q = queue.Queue(maxsize=100)
        uid = current_user_id()
        with _stream_lock:
            _stream_subscribers.add((q, uid))

        def gen():
            try:
                yield f"event: connected\ndata: {json.dumps({'user_id': uid})}\n\n"
                while True:
                    try:
                        payload = q.get(timeout=15)
                    except queue.Empty:
                        yield ": heartbeat\n\n"
                        continue
                    yield (f"event: {payload.get('type', 'message')}\n"
                           f"data: {json.dumps(payload)}\n\n")
            finally:
                with _stream_lock:
                    _stream_subscribers.discard((q, uid))

        return Response(gen(), mimetype="text/event-stream", headers={
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    app.config["PUBLISH_EVENT"] = _publish_event
    _upstox_streams = {}

    def _fetch_chain(symbol, expiry=None):
        fetcher = options_chain_fetcher or _fetch_options_chain_yahoo
        try:
            data = fetcher({symbol: market.get(symbol)["currency"]},
                           expiry=expiry) or {}
        except TypeError:
            data = fetcher({symbol: market.get(symbol)["currency"]}) or {}
        row = data.get(symbol.upper())
        if not row:
            return None
        saved = fundamentals_cache.save_options_chain(symbol, row)
        options_chain_data[symbol.upper()] = saved
        try:
            fundamentals_cache.save_oi_snapshot(symbol, row)
        except Exception:
            pass
        try:  # ATM IV from the chain also feeds IV history/percentile
            spot = row.get("current_price")
            atm = None
            for c in row.get("calls") or []:
                if c.get("implied_volatility_pct") is None or spot is None:
                    continue
                if atm is None or abs(c["strike"] - spot) < abs(atm["strike"] - spot):
                    atm = c
            if atm is not None:
                fundamentals_cache.record_iv_snapshot(
                    symbol, atm["implied_volatility_pct"],
                    realized_vol_pct(market.closes(symbol.upper())))
        except Exception:
            pass
        return saved

    @app.get("/api/stocks/<symbol>/options/chain")
    def api_options_chain(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        expiry = request.args.get("expiry")
        cached = options_chain_data.get(sym)
        if cached and (not expiry or cached.get("expiry") == expiry):
            return jsonify(symbol=sym, chain=cached, cached=True)
        row = _fetch_chain(sym, expiry)
        if row is None:
            return jsonify(error="Options chain unavailable from provider"), 502
        return jsonify(symbol=sym, chain=row, cached=True)

    @app.get("/api/stocks/<symbol>/options/analytics")
    def api_options_analytics(symbol):
        sym = symbol.upper()
        if not market.has(sym):
            return jsonify(error="Unknown symbol"), 404
        kind = (request.args.get("kind") or "call").lower()
        if kind not in {"call", "put"}:
            return jsonify(error="kind must be call or put"), 400
        try:
            rate = float(request.args.get("r", 0) or 0)
        except (TypeError, ValueError):
            return jsonify(error="r must be a number"), 400
        expiry = request.args.get("expiry")
        chain = options_chain_data.get(sym)
        if chain is None or (expiry and chain.get("expiry") != expiry):
            chain = _fetch_chain(sym, expiry)
        if chain is None:
            return jsonify(error="Options chain unavailable from provider"), 502
        try:
            spot = float(chain.get("current_price") or market.get(sym)["price"])
        except (TypeError, ValueError):
            spot = float(market.get(sym)["price"])
        try:
            expiry_date = datetime.strptime(str(chain.get("expiry"))[:10], "%Y-%m-%d")
            days = max(1, (expiry_date - datetime.now()).days)
        except (TypeError, ValueError):
            days = 30
        rows = chain.get(kind + "s") or chain.get(kind) or []
        return jsonify(
            symbol=sym, expiry=chain.get("expiry"),
            **options_analytics(rows, spot, days / 365.0, r=rate, kind=kind,
                                iv_history=fundamentals_cache.iv_history(sym)))

    @app.get("/api/stocks/<symbol>/options/oi-changes")
    def api_options_oi_changes(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        expiry, changes = fundamentals_cache.oi_changes(
            sym, request.args.get("expiry") or None)
        return jsonify(symbol=sym, expiry=expiry, changes=changes,
                       note=None if changes else
                       "Fetch the chain twice (refresh) to compare OI batches.")

    def evaluate_oi_alerts(uid):
        """Fire once per new OI batch when a strike's OI change crosses
        the alert threshold (evaluated on list read, like price alerts)."""
        fired = []
        for row in store.oi_alerts(uid, active_only=True):
            expiry, ts = fundamentals_cache.latest_oi_batch(row["symbol"])
            if not ts:
                continue
            batch = f"{expiry}@{ts}"
            if row.get("last_batch") == batch:
                continue
            _, changes = fundamentals_cache.oi_changes(row["symbol"], expiry)
            hit = None
            for c in changes:
                if row["kind"] != "any" and c["kind"] != row["kind"]:
                    continue
                if row["strike"] is not None and float(c["strike"]) != float(row["strike"]):
                    continue
                pct = c["change_pct"]
                if pct is None:  # new strike appearing from zero base
                    if row["direction"] == "above" and c["change"] > 0:
                        hit = c
                        break
                    continue
                if row["direction"] == "above" and pct >= row["threshold_pct"]:
                    hit = c
                    break
                if row["direction"] == "below" and pct <= -row["threshold_pct"]:
                    hit = c
                    break
            if hit:
                store.add_notification(
                    uid, "oi_alert",
                    f"{row['symbol']} OI {hit['kind']} {hit['strike']} "
                    f"{'+' if hit['change'] >= 0 else ''}{hit['change']}",
                    body=f"Open interest for {hit['kind']} strike "
                         f"{hit['strike']} moved {hit['change']} "
                         f"({hit['change_pct']}%) in the latest chain fetch.",
                    link=f"/stock/{row['symbol']}")
                store.oi_alert_update(row["id"], triggered=True)
                fired.append(row["id"])
            store.oi_alert_update(row["id"], last_batch=batch)
        return fired

    _oi_alert_state = {"running": False, "at": 0.0}

    def maybe_check_oi_alerts(force=False, threaded=False):
        """Hourly background evaluation (also evaluated on list read)."""
        if _oi_alert_state["running"]:
            return False
        now = time.time()
        if not force and now - _oi_alert_state["at"] < 3600:
            return False
        _oi_alert_state["at"] = now

        def work():
            try:
                for uid in store.oi_alert_user_ids():
                    evaluate_oi_alerts(uid)
            except Exception:
                pass
            finally:
                _oi_alert_state["running"] = False

        if threaded:
            _oi_alert_state["running"] = True
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return True

    app.config["CHECK_OI_ALERTS"] = maybe_check_oi_alerts

    @app.get("/api/oi-alerts")
    def api_oi_alerts():
        evaluate_oi_alerts(current_user_id())
        return jsonify(store.oi_alerts(current_user_id()))

    @app.post("/api/oi-alerts")
    def api_oi_alert_create():
        data = request.get_json(silent=True) or {}
        symbol = str(data.get("symbol", "")).upper()
        kind = str(data.get("kind", "any")).lower()
        direction = str(data.get("direction", "above")).lower()
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        if kind not in {"call", "put", "any"}:
            return jsonify(error="kind must be call, put or any"), 400
        if direction not in {"above", "below"}:
            return jsonify(error="direction must be above or below"), 400
        try:
            threshold = float(data["threshold_pct"])
        except (KeyError, TypeError, ValueError):
            return jsonify(error="threshold_pct (number) is required"), 400
        if not 0 < threshold <= 1000:
            return jsonify(error="threshold_pct must be between 0 and 1000"), 400
        strike = data.get("strike")
        if strike not in (None, ""):
            try:
                strike = float(strike)
            except (TypeError, ValueError):
                return jsonify(error="strike must be a number"), 400
            if strike <= 0:
                return jsonify(error="strike must be positive"), 400
        else:
            strike = None
        expiry, ts = fundamentals_cache.latest_oi_batch(symbol)
        row = store.create_oi_alert(
            current_user_id(), symbol, strike, kind, threshold, direction,
            last_batch=f"{expiry}@{ts}" if ts else None)
        return jsonify(row), 201

    @app.delete("/api/oi-alerts/<int:oid>")
    def api_oi_alert_delete(oid):
        row = store.oi_alert(oid)
        if row is None or row["user_id"] != current_user_id():
            return jsonify(error="Unknown OI alert"), 404
        store.delete_oi_alert(oid, current_user_id())
        return jsonify(id=oid, removed=True)

    @app.post("/api/stocks/<symbol>/options/chain/refresh")
    def api_options_chain_refresh(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        row = _fetch_chain(sym, request.args.get("expiry"))
        if row is None:
            return jsonify(error="Options chain unavailable from provider"), 502
        return jsonify(symbol=sym, chain=row, cached=True)

    def _fetch_index_chain(key, expiry=None):
        fetcher = options_chain_fetcher or _fetch_index_options_chain_yahoo
        try:
            data = fetcher(key, expiry=expiry) or {}
        except TypeError:
            data = fetcher({key: INDEX_OPTIONS[key]["currency"]}) or {}
        row = data.get(key.upper()) if isinstance(data, dict) else None
        if not row:
            return None
        saved = fundamentals_cache.save_options_chain(key, row)
        options_chain_data[key.upper()] = saved
        return saved

    def _upstox_index_chain(key, spec, expiry):
        from brokerdata import BrokerError, UPSTOX_INDEX_KEYS, fetch_upstox_option_chain
        if key not in UPSTOX_INDEX_KEYS:
            return jsonify(error="Upstox option chains are supported for Indian indices only"), 400
        try:
            row = fetch_upstox_option_chain(key, _broker_creds(current_user_id(), "upstox"), expiry)
            return jsonify(symbol=key, name=spec["name"], chain=row,
                           provider="upstox", cached=False, index=True)
        except BrokerError as exc:
            return _upstox_error(exc)
        except Exception:
            return jsonify(error="Upstox option chain request failed"), 502

    @app.get("/api/indices/<name>/options/chain")
    def api_index_options_chain(name):
        key = name.upper()
        spec = INDEX_OPTIONS.get(key)
        if not spec:
            return jsonify(error="Unknown index (try NIFTY, BANKNIFTY, "
                                 "FINNIFTY, SENSEX, SPX, NDX)"), 404
        expiry = request.args.get("expiry")
        if request.args.get("provider") == "upstox":
            return _upstox_index_chain(key, spec, expiry)
        cached = options_chain_data.get(key)
        if cached and (not expiry or cached.get("expiry") == expiry):
            return jsonify(symbol=key, name=spec["name"], chain=cached,
                           cached=True, index=True)
        row = _fetch_index_chain(key, expiry)
        if row is None:
            return jsonify(error="Index options chain unavailable from "
                                 "provider"), 502
        return jsonify(symbol=key, name=spec["name"], chain=row,
                       cached=True, index=True)

    @app.post("/api/indices/<name>/options/chain/refresh")
    def api_index_options_chain_refresh(name):
        key = name.upper()
        spec = INDEX_OPTIONS.get(key)
        if not spec:
            return jsonify(error="Unknown index (try NIFTY, BANKNIFTY, "
                                 "FINNIFTY, SENSEX, SPX, NDX)"), 404
        if request.args.get("provider") == "upstox":
            return _upstox_index_chain(key, spec, request.args.get("expiry"))
        row = _fetch_index_chain(key, request.args.get("expiry"))
        if row is None:
            return jsonify(error="Index options chain unavailable from "
                                 "provider"), 502
        return jsonify(symbol=key, name=spec["name"], chain=row,
                       cached=True, index=True)

    @app.get("/api/trending-news")
    def api_trending_news():
        try:
            days = int(request.args.get("days", 7))
        except ValueError:
            return jsonify(error="days must be a number"), 400
        if not 1 <= days <= 30:
            return jsonify(error="days must be between 1 and 30"), 400
        payload = trending_news(news_data, market, days=days)
        for row in payload["trending"]:
            row["atm_iv_pct"] = (options_data.get(row["symbol"]) or {}).get("atm_iv_pct")
            row["iv_percentile_pct"] = None
            if row["atm_iv_pct"] is not None:
                try:
                    _st = iv_stats(fundamentals_cache.iv_history(row["symbol"]))
                    if _st["count"] >= 5:
                        row["iv_percentile_pct"] = _st["iv_percentile_pct"]
                except Exception:
                    pass
        return jsonify(**payload)

    @app.post("/api/news/refresh-all")
    def api_news_refresh_all():
        maybe_refresh_news(force=True)  # synchronous when not threaded
        updated = sum(1 for s in market.symbols() if s in news_data)
        return jsonify(updated_symbols=updated)

    @app.post("/api/portfolio/import-csv")
    def api_portfolio_import_csv():
        csv_text = None
        upload = request.files.get("file") if request.files else None
        if upload is not None:
            raw = upload.read()
            if raw[:2] == b"PK":  # xlsx (zip) upload
                try:
                    import openpyxl as _op

                    _wb = _op.load_workbook(io.BytesIO(raw), read_only=True,
                                            data_only=True)
                    _buf = io.StringIO()
                    _w = csv.writer(_buf)
                    for _row in _wb.active.iter_rows(values_only=True):
                        _w.writerow(["" if v is None else v for v in _row])
                    csv_text = _buf.getvalue()
                except ImportError:
                    return jsonify(error="Excel import needs the openpyxl package"), 400
                except Exception as exc:
                    return jsonify(error=f"Could not read Excel file: {exc}"), 400
            else:
                csv_text = raw.decode("utf-8", "replace")
        else:
            data = request.get_json(silent=True) or {}
            csv_text = data.get("csv")
        if not isinstance(csv_text, str) or not csv_text.strip():
            return jsonify(error="csv text is required"), 400
        try:
            rows = parse_broker_csv(csv_text)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        uid = current_user_id()
        try:  # safety snapshot before mutating holdings
            backup_name = _write_backup_file().name
        except Exception:
            backup_name = None
        imported, skipped, unknown = 0, 0, []

        def _clean(token):
            u = (token or "").upper().strip()
            for cand in (u, u.split(".")[0], u.split("-")[0], u.split()[0] if u else ""):
                if cand and market.has(cand):
                    return cand
            return None

        for r in rows:
            sym = _clean(r["symbol_raw"])
            if sym is None:
                if r["symbol_raw"]:
                    unknown.append(r["symbol_raw"])
                skipped += 1
                continue
            qty, avg = r.get("qty"), r.get("avg_buy_price")
            if qty is None or avg is None or qty <= 0 or avg <= 0:
                skipped += 1
                continue
            store.holding_add(sym, qty, avg, user_id=uid)
            imported += 1
        counts = {"imported": imported, "skipped": skipped,
                  "unknown": unknown, "backup": backup_name}
        audit("import_csv", str(counts))
        return jsonify(counts)

    # -- API: paper trading ------------------------------------------------------------
    def _paper_prices(symbols):
        out = {}
        for s in symbols:
            q = market.get(s)
            if q:
                out[s] = {"price": q["price"], "currency": q["currency"]}
        return out

    @app.get("/api/paper-trades")
    def api_paper_trades():
        trades = store.paper_trades(current_user_id())
        _cas = {}
        for _s in {t["symbol"] for t in trades}:
            _ca = fundamentals_cache.corp_actions(_s)
            if _ca:
                _cas[_s] = _ca
        summary = paper_summary(trades, _paper_prices({t["symbol"] for t in trades}),
                                corp_actions=_cas)
        return jsonify(trades=trades, **summary)

    @app.get("/api/paper-trades/tax")
    def api_paper_tax():
        jurisdiction = (request.args.get("jurisdiction") or "IN").upper()
        if jurisdiction not in {"IN", "US"}:
            return jsonify(error="jurisdiction must be IN or US"), 400
        trades = store.paper_trades(current_user_id())
        corp = {}
        for s in {t["symbol"] for t in trades}:
            ca = fundamentals_cache.corp_actions(s)
            if ca:
                corp[s] = ca
        return jsonify(**tax_report(trades, jurisdiction, corp_actions=corp))

    @app.get("/api/paper-trades/stress")
    def api_paper_stress():
        scenario = request.args.get("scenario")
        if scenario is not None and scenario not in STRESS_SCENARIOS:
            return jsonify(error=f"scenario must be one of {sorted(STRESS_SCENARIOS)}"), 400
        trades = store.paper_trades(current_user_id())
        summary = paper_summary(trades, _paper_prices({t["symbol"] for t in trades}))
        positions = []
        for p in summary.get("positions") or []:
            qty = float(p.get("qty") or 0.0)
            px = float(p.get("current_price") or 0.0)
            if abs(qty) * px <= 0:
                continue
            positions.append({
                "symbol": p["symbol"], "market_value": abs(qty) * px,
                "sector": (market.get(p["symbol"]) or {}).get("sector"),
            })
        betas = {p["symbol"]: beta_vs_benchmark(market, p["symbol"])
                 for p in positions}
        keys = [scenario] if scenario else list(STRESS_SCENARIOS)
        return jsonify(betas=betas,
                       scenarios={k: stress_test_portfolio(
                           positions, betas=betas, scenario=k) for k in keys})

    @app.post("/api/paper-trades")
    def api_paper_trade_add():
        data = request.get_json(silent=True) or {}
        sym = str(data.get("symbol", "")).upper()
        if not market.has(sym):
            return jsonify(error="Unknown symbol"), 400
        side = str(data.get("side", "")).lower()
        if side not in ("buy", "sell"):
            return jsonify(error="side must be buy or sell"), 400
        try:
            qty = float(data["qty"])
        except (KeyError, TypeError, ValueError):
            return jsonify(error="qty (number) is required"), 400
        if qty <= 0:
            return jsonify(error="qty must be > 0"), 400
        price = data.get("price")
        if price is None:
            price = market.get(sym)["price"]
        try:
            price = float(price)
        except (TypeError, ValueError):
            return jsonify(error="price must be a number"), 400
        if price <= 0:
            return jsonify(error="price must be > 0"), 400
        row = store.paper_trade_add(current_user_id(), sym, side, qty, price,
                                    source="manual",
                                    note=str(data.get("note") or "")[:200])
        audit("paper_trade", f"{side} {qty} {sym} @{price}")
        return jsonify(row), 201

    @app.post("/api/paper-trades/from-backtest")
    def api_paper_from_backtest():
        data = request.get_json(silent=True) or {}
        sym = str(data.get("symbol", "")).upper()
        if not market.has(sym):
            return jsonify(error="Unknown symbol"), 404
        try:
            qty = float(data.get("qty", 1) or 1)
        except (TypeError, ValueError):
            return jsonify(error="qty must be a number"), 400
        if qty <= 0:
            return jsonify(error="qty must be > 0"), 400
        result, err = _run_backtest(sym, lambda k, d=None: data.get(k, d))
        if err:
            return err
        trades = result.get("trades") or []
        want_long = bool(trades and trades[-1]["action"] == "buy")
        uid = current_user_id()
        price = market.get(sym)["price"]
        cur_summary = paper_summary(store.paper_trades(uid), {sym: {"price": price, "currency": market.get(sym)["currency"]}})
        cur = next((p["qty"] for p in cur_summary["positions"] if p["symbol"] == sym), 0.0)
        source = f"backtest:{result['strategy']}"
        action, row = "none", None
        if want_long and cur <= 0:
            row = store.paper_trade_add(uid, sym, "buy", qty, price, source=source)
            action = "buy"
        elif not want_long and cur > 0:
            row = store.paper_trade_add(uid, sym, "sell", cur, price, source=source)
            action = "sell"
        if row:
            audit("paper_trade_follow", f"{action} {sym} ({source})")
        return jsonify(action=action, trade=row, stance_long=want_long,
                       net_qty_before=cur, strategy=result["strategy"])

    @app.delete("/api/paper-trades/<int:tid>")
    def api_paper_trade_delete(tid):
        uid = current_user_id()
        if store.paper_trade(tid, uid) is None:
            return jsonify(error="Unknown paper trade"), 404
        store.paper_trade_delete(tid, uid)
        return jsonify(id=tid, removed=True)

    # -- API: web-push subscriptions ---------------------------------------------------
    @app.get("/api/push/vapid-public-key")
    def api_vapid_public_key():
        return jsonify(public_key=_vapid["pub"], configured=_vapid["configured"])

    @app.post("/api/push/subscribe")
    def api_push_subscribe():
        data = request.get_json(silent=True) or {}
        sub = data.get("subscription") or {}
        endpoint = str(sub.get("endpoint", ""))
        keys = sub.get("keys") or {}
        if not endpoint.startswith("https://") or not keys.get("p256dh") \
                or not keys.get("auth"):
            return jsonify(error="subscription with endpoint and keys{p256dh,auth} required"), 400
        row = store.save_subscription(current_user_id(), endpoint,
                                      str(keys["p256dh"]), str(keys["auth"]))
        return jsonify(subscriptions=row), 201

    @app.delete("/api/push/subscribe")
    def api_push_unsubscribe():
        data = request.get_json(silent=True) or {}
        endpoint = str(data.get("endpoint", ""))
        if not endpoint:
            return jsonify(error="endpoint is required"), 400
        store.delete_subscription(current_user_id(), endpoint)
        return jsonify(removed=True)

    @app.get("/api/stocks/<symbol>/earnings-events")
    def api_earnings_events(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        histories = ensure_earnings_histories([sym])
        events = earnings_events(market, sym, histories.get(sym, []))
        return jsonify(symbol=sym, events=events,
                       stats=earnings_event_stats(events))

    @app.get("/api/stocks/<symbol>/earnings-surprises")
    def api_earnings_surprises(symbol):
        if not market.has(sym := symbol.upper()):
            return jsonify(error="Unknown symbol"), 404
        return jsonify(symbol=sym, surprises=ensure_earnings_surprises(sym))

    @app.errorhandler(404)
    def not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify(error="Not found"), 404
        return "Not found", 404

    # -- API v1 aliases (5.8): additive; legacy /api paths keep working ------
    _v1_rules = []
    for rule in list(app.url_map.iter_rules()):
        if not rule.rule.startswith("/api/") or rule.rule.startswith("/api/v1/"):
            continue
        if rule.endpoint == "static":
            continue
        methods = sorted((rule.methods or set()) - {"HEAD", "OPTIONS"})
        if not methods:
            continue
        v1_rule = "/api/v1" + rule.rule[len("/api"):]
        app.add_url_rule(v1_rule, endpoint=f"v1_{rule.endpoint}",
                         view_func=app.view_functions[rule.endpoint],
                         methods=methods)
        _v1_rules.append((v1_rule, methods, rule.rule))
    for v1_rule, methods, legacy in _v1_rules:
        ENDPOINTS.append(("API v1", "/".join(methods), v1_rule,
                          f"Alias of {legacy}"))

    return app


# Honours STOCK_MARKET_MODE so WSGI servers (gunicorn app:app) serve the
# configured mode with the live thread running. When the env var is unset
# (imports by tests/tools), stay cold: no thread, no background logging.
_env_mode = os.environ.get("STOCK_MARKET_MODE")
app = create_app(market_mode=_env_mode or "simulated",
                 start_live=bool(_env_mode))


if __name__ == "__main__":
    # Import-safe simulated app above is only a placeholder; running the
    # script serves the configured mode (auto = real Yahoo data where
    # available, simulated fallback per symbol).
    mode = os.environ.get("STOCK_MARKET_MODE", "auto")
    app = create_app(market_mode=mode)
    app.run(debug=True, port=5000, threaded=True)
