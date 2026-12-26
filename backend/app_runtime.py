"""Stock market tracker - Flask app.

Run:  python app.py   then open http://127.0.0.1:5000
Set STOCK_MARKET_MODE=simulated|auto|real to choose the data source
(default when run as a script: auto - Yahoo Finance where available,
simulated fallback per symbol).
"""

import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import (
    Flask,
)

from backend.db import get_store
from backend.market import MarketEngine
from backend.observability import MetricsRegistry
from backend.security import build_rate_limiters
from backend.web.docs import docs_bp
from backend.web.extensions import init_extensions

# Fields consumed by the market list pages. Detail and chart endpoints keep
# their richer contracts; this projection keeps the full-universe list small.
STOCK_LIST_FIELDS = (
    "symbol", "name", "country", "currency", "price", "change",
    "change_pct", "updated_at", "data_source", "source_timestamp",
    "received_at", "freshness_state", "age_seconds", "sparkline", "real",
)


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
               webpush_sender=None, feed_manager=None):
    db_path = db_path or os.environ.get("STOCK_DB_PATH", "stock.db")
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app = Flask(
        __name__,
        template_folder=os.path.join(app_root, "templates"),
        static_folder=os.path.join(app_root, "static"),
    )
    app.register_blueprint(docs_bp)
    https_enabled = os.environ.get("STOCK_HTTPS", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }
    # Secure deployments must not use the public development signing key.
    secret = os.environ.get("STOCK_SECRET_KEY", "")
    development_secret = "dev-only-change-me-in-production"
    if https_enabled and (not secret.strip() or secret.strip() == development_secret):
        raise RuntimeError("STOCK_SECRET_KEY must be set to a private value when STOCK_HTTPS is enabled")
    app.secret_key = secret or development_secret
    app.config.update(
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=https_enabled,
        STOCK_HTTPS=https_enabled,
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
    app.config["RATE_LIMITERS"] = build_rate_limiters(
        os.environ.get("STOCK_QUEUE_URL", "").strip(),
        {"default": app.config["RATE_LIMIT_PER_MIN"],
         "auth": _env_int("STOCK_AUTH_RATE_LIMIT_PER_MIN", 60)})
    app.config.setdefault("CSRF_EXEMPT_ENDPOINTS", set())
    cache = None
    if market is None:
        provider = None
        if market_mode != "simulated":
            from backend.realdata import PriceCache

            cache = PriceCache(db_path)  # shares stock.db with the Store
            provider_name = os.environ.get("STOCK_DATA_PROVIDER", "").strip()
            if provider_name:
                try:
                    from backend.providers import discover_providers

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
    from backend.billing import PLANS as _BILLING_PLANS
    for _pid, _plan in _BILLING_PLANS.items():
        try:
            store.upsert_plan(_pid, _plan["name"], _plan["price_usd"],
                              _plan["max_alerts"], _plan["max_api_keys"])
        except Exception:
            pass  # plan seeding is best-effort; defaults still apply

    from backend.billing import stripe_client_from_env
    app.config.setdefault(
        "STRIPE_CLIENT",
        stripe_client_from_env(store, os.environ, app.config.get("STRIPE_TRANSPORT")))
    app.config["CSRF_EXEMPT_ENDPOINTS"] = set(
        app.config.get("CSRF_EXEMPT_ENDPOINTS") or ()) | {"billing.api_billing_webhook"}

    metrics = MetricsRegistry()
    app.config["METRICS"] = metrics
    init_extensions(app, store=store, market=market, metrics=metrics)
    _started_at = time.time()

    # External OAuth/OIDC providers: configured via STOCK_OIDC_* env vars, or
    # injected through app.config["OIDC_PROVIDERS"] for tests/embedders.
    from backend.oidc import OIDCClient, providers_from_env
    _base_url = (os.environ.get("STOCK_BASE_URL")
                 or app.config.get("STOCK_BASE_URL")
                 or "http://127.0.0.1:5000")
    _oidc_clients: dict[str, OIDCClient] = {
        name: OIDCClient(cfg, transport=app.config.get("OIDC_TRANSPORT"))
        for name, cfg in providers_from_env(os.environ, _base_url).items()
    }
    for _name, _cfg in (app.config.get("OIDC_PROVIDERS") or {}).items():
        _oidc_clients[str(_name)] = (
            _cfg if isinstance(_cfg, OIDCClient)
            else OIDCClient(_cfg, transport=app.config.get("OIDC_TRANSPORT")))
    app.config["OIDC_CLIENTS"] = _oidc_clients

    from types import SimpleNamespace

    from backend.web.runtime_handlers import register_runtime_handlers
    _ctx = SimpleNamespace(**globals(), **locals())
    register_runtime_handlers(app, _ctx)
    return app



