"""SQLite persistence for the watchlist and portfolio holdings (stdlib only)."""

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date

_AUDIT_LOCK = threading.Lock()


def _content_hash(value):
    """SHA-256 of a before/after value (dicts serialised canonically)."""
    import hashlib
    if value is None:
        return ""
    raw = value if isinstance(value, str) else json.dumps(
        value, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class _SlowQueryLoggingConnection:
    """sqlite3 connection proxy that logs slow statements by shape only.

    Enabled only when STOCK_SLOW_QUERY_MS is set; parameter values are never
    logged (observability.params_shape records Python types only).
    """

    def __init__(self, conn, threshold_ms):
        self._conn = conn
        self._threshold_ms = float(threshold_ms)

    def _timed(self, fn, sql, *args):
        started = time.perf_counter()
        try:
            return fn(sql, *args)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            if duration_ms >= self._threshold_ms:
                try:
                    from backend.observability import log_slow_query
                    params = args[0] if args else None
                    log_slow_query(duration_ms, sql, params,
                                   threshold_ms=self._threshold_ms)
                except Exception:
                    pass  # observability must never break a query

    def execute(self, sql, parameters=()):
        return self._timed(self._conn.execute, sql, parameters)

    def executemany(self, sql, seq_of_parameters):
        return self._timed(self._conn.executemany, sql, seq_of_parameters)

    def executescript(self, sql_script):
        return self._timed(self._conn.executescript, sql_script)

    def __getattr__(self, name):
        return getattr(self._conn, name)

SCHEMA = """
CREATE TABLE IF NOT EXISTS watchlist (
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, symbol)
);
CREATE TABLE IF NOT EXISTS holdings (
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    qty REAL NOT NULL CHECK (qty > 0),
    avg_buy_price REAL NOT NULL CHECK (avg_buy_price > 0),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    bought_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, symbol)
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    session_version INTEGER NOT NULL DEFAULT 1,
    totp_secret_enc TEXT,
    totp_enabled INTEGER NOT NULL DEFAULT 0,
    totp_last_step INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    condition TEXT NOT NULL CHECK (condition IN ('above', 'below', 'trailing')),
    target_price REAL NOT NULL CHECK (target_price > 0),
    note TEXT NOT NULL DEFAULT '',
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    trailing_pct REAL,
    peak_price REAL,
    active INTEGER NOT NULL DEFAULT 1,
    triggered_at TEXT,
    triggered_price REAL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS prediction_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    horizon_days INTEGER NOT NULL,
    base_price REAL NOT NULL,
    predicted_price REAL NOT NULL,
    signal TEXT NOT NULL DEFAULT '',
    confidence TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'live',
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    relative_change_pct REAL,
    relative_signal TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, symbol, as_of_date, horizon_days)
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'info',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    read_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL DEFAULT '',
    key_hash TEXT NOT NULL UNIQUE,
    prefix TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_used_at TEXT
);
CREATE TABLE IF NOT EXISTS api_key_usage (
    key_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (key_id, day)
);
CREATE TABLE IF NOT EXISTS workspaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    owner_id INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workspace_members (
    workspace_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'viewer',
    joined_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_workspace_members_user
    ON workspace_members (user_id);
CREATE TABLE IF NOT EXISTS workspace_invites (
    token TEXT PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'viewer',
    invited_by INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TEXT,
    accepted_at TEXT,
    accepted_by INTEGER
);
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    price_usd REAL NOT NULL DEFAULT 0,
    max_alerts INTEGER NOT NULL DEFAULT 5,
    max_api_keys INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS subscriptions (
    user_id INTEGER PRIMARY KEY,
    plan_id TEXT NOT NULL DEFAULT 'free',
    status TEXT NOT NULL DEFAULT 'active',
    stripe_customer_id TEXT,
    stripe_subscription_id TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS watchlist_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, name)
);
CREATE TABLE IF NOT EXISTS watchlist_group_members (
    group_id INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    PRIMARY KEY (group_id, symbol)
);
CREATE TABLE IF NOT EXISTS signal_state (
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    signal TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, symbol)
);
CREATE TABLE IF NOT EXISTS prediction_cache (
    symbol TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    computed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS audit_chain (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    before_hash TEXT NOT NULL DEFAULT '',
    after_hash TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_audit_chain_user ON audit_chain (user_id, id);
CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    url TEXT NOT NULL,
    envelope_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_attempt_at TEXT,
    last_status INTEGER,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT,
    delivered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_due
    ON webhook_deliveries (status, next_attempt_at);
CREATE TABLE IF NOT EXISTS analyst_target_state (
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    above_target INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, symbol)
);
CREATE TABLE IF NOT EXISTS prediction_state (
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    change_pct REAL NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, symbol)
);
CREATE TABLE IF NOT EXISTS fundamental_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    metric TEXT NOT NULL CHECK (metric IN ('pe', 'target_upside', 'recommendation', 'rsi', 'mtf_score', 'news_sentiment', 'iv_percentile')),
    threshold REAL NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('above', 'below')),
    active INTEGER NOT NULL DEFAULT 1,
    last_value REAL,
    triggered_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS formula_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    formula TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    last_value REAL,
    triggered_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS strategy_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    entry_expr TEXT NOT NULL,
    exit_expr TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    last_signal TEXT,
    last_trade_date TEXT,
    triggered_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS oi_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    strike REAL,
    kind TEXT NOT NULL DEFAULT 'any' CHECK (kind IN ('call', 'put', 'any')),
    threshold_pct REAL NOT NULL,
    direction TEXT NOT NULL DEFAULT 'above' CHECK (direction IN ('above', 'below')),
    active INTEGER NOT NULL DEFAULT 1,
    last_batch TEXT,
    triggered_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',
    progress_done INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER NOT NULL DEFAULT 0,
    result_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS broker_credentials (
    user_id INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL,
    api_key_enc TEXT,
    access_token_enc TEXT,
    client_id TEXT,
    extra_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, provider)
);
CREATE TABLE IF NOT EXISTS saved_layouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    name TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS saved_backtests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    fast INTEGER NOT NULL, slow INTEGER NOT NULL, fee REAL NOT NULL,
    final_value REAL, total_return_pct REAL, buyhold_return_pct REAL,
    max_drawdown_pct REAL, n_trades INTEGER,
    closed_trades INTEGER, win_rate_pct REAL, avg_win_pct REAL, avg_loss_pct REAL,
    sharpe_ratio REAL, sortino_ratio REAL, cagr_pct REAL, exposure_pct REAL,
    max_dd_duration_bars INTEGER,
    strategy TEXT NOT NULL DEFAULT 'sma',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS paper_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    qty REAL NOT NULL CHECK (qty > 0),
    price REAL NOT NULL CHECK (price > 0),
    source TEXT NOT NULL DEFAULT 'manual',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS alert_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    name TEXT NOT NULL,
    condition TEXT NOT NULL,
    trailing_pct REAL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, name)
);
CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER NOT NULL DEFAULT 0,
    key TEXT NOT NULL,
    value TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS pending_digest (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'info',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS screener_presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    name TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, name)
);
CREATE INDEX IF NOT EXISTS idx_prediction_log_user_date
    ON prediction_log (user_id, as_of_date);
CREATE INDEX IF NOT EXISTS idx_prediction_log_symbol_date
    ON prediction_log (symbol, as_of_date);
CREATE INDEX IF NOT EXISTS idx_alerts_user_active ON alerts (user_id, active);
CREATE INDEX IF NOT EXISTS idx_notifications_user_id
    ON notifications (user_id, id DESC);
CREATE TABLE IF NOT EXISTS digest_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    horizon_days INTEGER NOT NULL DEFAULT 30,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_digest_snapshots_user
    ON digest_snapshots (user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_prediction_log_symbol_date
    ON prediction_log (symbol, as_of_date, horizon_days);
CREATE INDEX IF NOT EXISTS idx_prediction_log_user
    ON prediction_log (user_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_paper_trades_user
    ON paper_trades (user_id, id);
CREATE INDEX IF NOT EXISTS idx_alerts_user_active
    ON alerts (user_id, active);
CREATE INDEX IF NOT EXISTS idx_audit_log_user
    ON audit_log (user_id, id DESC);

CREATE TABLE IF NOT EXISTS share_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL DEFAULT 0,
    workspace_id INTEGER,
    kind TEXT NOT NULL DEFAULT 'snapshot',
    payload_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS oauth_accounts (
    provider TEXT NOT NULL,
    sub TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    linked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (provider, sub)
);
CREATE INDEX IF NOT EXISTS idx_oauth_accounts_user ON oauth_accounts (user_id);
CREATE TABLE IF NOT EXISTS stripe_webhook_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS nifty_market_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument TEXT NOT NULL,
    price REAL NOT NULL,
    source_ts TEXT NOT NULL,
    receive_ts TEXT NOT NULL,
    source TEXT NOT NULL,
    is_simulated INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_nifty_obs_inst_ts ON nifty_market_observations (instrument, source_ts);
CREATE TABLE IF NOT EXISTS nifty_intraday_candles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument TEXT NOT NULL,
    interval TEXT NOT NULL,
    candle_ts TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    UNIQUE(instrument, interval, candle_ts, source)
);
CREATE INDEX IF NOT EXISTS idx_nifty_candles_lookup ON nifty_intraday_candles (instrument, interval, candle_ts);
CREATE TABLE IF NOT EXISTS nifty_options_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument TEXT NOT NULL,
    expiry TEXT NOT NULL,
    strike REAL NOT NULL,
    option_type TEXT NOT NULL,
    ltp REAL NOT NULL DEFAULT 0.0,
    oi INTEGER NOT NULL DEFAULT 0,
    iv REAL NOT NULL DEFAULT 0.0,
    source_ts TEXT NOT NULL,
    receive_ts TEXT NOT NULL,
    source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nifty_opts_lookup ON nifty_options_observations (instrument, expiry, strike, option_type, source_ts);
CREATE TABLE IF NOT EXISTS nifty_prediction_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT UNIQUE NOT NULL,
    instrument TEXT NOT NULL,
    origin_ts TEXT NOT NULL,
    eval_ts TEXT NOT NULL,
    horizon TEXT NOT NULL,
    origin_price REAL NOT NULL,
    regime TEXT NOT NULL,
    score INTEGER NOT NULL,
    classification TEXT NOT NULL,
    confidence TEXT NOT NULL,
    expected_low REAL,
    expected_high REAL,
    invalidation_rule TEXT NOT NULL DEFAULT '',
    model_version TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_nifty_pred_origin ON nifty_prediction_snapshots (instrument, origin_ts);
CREATE TABLE IF NOT EXISTS nifty_prediction_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id INTEGER NOT NULL,
    event_ts TEXT NOT NULL,
    event_type TEXT NOT NULL,
    observed_price REAL NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_nifty_events_snap ON nifty_prediction_events (snapshot_id, event_ts);
CREATE TABLE IF NOT EXISTS nifty_prediction_outcomes (
    snapshot_id INTEGER PRIMARY KEY,
    eval_ts TEXT NOT NULL,
    actual_price REAL,
    outcome_status TEXT NOT NULL,
    range_hit INTEGER NOT NULL DEFAULT 0,
    mfe_pts REAL,
    mae_pts REAL,
    eval_method TEXT NOT NULL DEFAULT 'close_price',
    failure_tag TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

# User-content tables that will be scoped to a workspace. Account, auth,
# billing, notification-delivery and background-job tables stay user-level.
WORKSPACE_SCOPED_TABLES = (
    "watchlist", "holdings", "alerts", "prediction_log", "watchlist_groups",
    "signal_state", "analyst_target_state", "prediction_state",
    "fundamental_alerts", "formula_alerts", "strategy_alerts", "oi_alerts",
    "saved_layouts", "saved_backtests", "paper_trades", "alert_templates",
    "screener_presets", "digest_snapshots", "share_links",
)


class Store:
    dialect = "sqlite"

    def __init__(self, path="stock.db"):
        self.path = str(path)
        with self._connect() as conn:
            self.migrate(conn)
            self._migrate_user_columns(conn)
            self._migrate_workspace_columns(conn)
            self._backfill_workspaces(conn)
            self._backfill_workspace_columns(conn)

    @staticmethod
    def _backfill_workspaces(conn):
        """Give every existing user (including legacy user 0) a default
        workspace with an admin membership; idempotent."""
        ids = [0] + [r[0] for r in conn.execute("SELECT id FROM users").fetchall()
                     if r[0] != 0]
        for uid in ids:
            exists = conn.execute(
                "SELECT 1 FROM workspace_members WHERE user_id = ?", (uid,)).fetchone()
            if not exists:
                cur = conn.execute(
                    "INSERT INTO workspaces (name, owner_id) VALUES ('Personal', ?)",
                    (uid,))
                conn.execute(
                    "INSERT INTO workspace_members (workspace_id, user_id, role) "
                    "VALUES (?, ?, 'admin')", (cur.lastrowid, uid))

    def _table_columns(self, conn, table):
        if self.dialect == "postgres":
            rows = conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = ? "
                "ORDER BY ordinal_position", (table,)).fetchall()
            return [r[0] for r in rows]
        return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]

    def _migrate_workspace_columns(self, conn):
        """Add nullable workspace_id columns and indexes to existing tables."""
        for table in WORKSPACE_SCOPED_TABLES:
            if "workspace_id" not in self._table_columns(conn, table):
                conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN workspace_id INTEGER")
            conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table}_workspace "
                f"ON {table} (workspace_id)")

    @staticmethod
    def _personal_workspace_id(conn, user_id):
        """First owned workspace for the user, else first membership."""
        for sql in (
            "SELECT w.id FROM workspaces w "
            "JOIN workspace_members m ON m.workspace_id = w.id "
            "WHERE m.user_id = ? AND w.owner_id = ? ORDER BY w.id LIMIT 1",
            "SELECT w.id FROM workspaces w "
            "JOIN workspace_members m ON m.workspace_id = w.id "
            "WHERE m.user_id = ? ORDER BY w.id LIMIT 1",
        ):
            row = conn.execute(
                sql, (int(user_id or 0), int(user_id or 0))
                if sql.count("?") == 2 else (int(user_id or 0),)).fetchone()
            if row:
                return row[0]
        return None

    def _backfill_workspace_columns(self, conn):
        """Attach existing records to their owner's personal workspace.

        Idempotent: only rows with NULL workspace_id are touched, and rows
        whose owner has no workspace yet stay NULL for a later pass.
        """
        for table in WORKSPACE_SCOPED_TABLES:
            owners = [r[0] for r in conn.execute(
                f"SELECT DISTINCT user_id FROM {table} "
                "WHERE workspace_id IS NULL AND user_id IS NOT NULL")]
            for uid in owners:
                ws_id = self._personal_workspace_id(conn, uid)
                if ws_id is not None:
                    conn.execute(
                        f"UPDATE {table} SET workspace_id = ? "
                        "WHERE user_id = ? AND workspace_id IS NULL",
                        (int(ws_id), uid))

    @staticmethod
    def _check_workspace(conn, workspace_id, user_id, action="read"):
        """Return ``(allowed, ws_id)`` for an explicit workspace scope.

        Legacy callers pass ``workspace_id=None`` and keep their historical
        user-scoped behaviour. When a workspace is supplied the user must be a
        member, and writes additionally require the editor role.
        """
        if workspace_id is None:
            return True, None
        try:
            ws_id = int(workspace_id)
        except (TypeError, ValueError):
            return False, None
        row = conn.execute(
            "SELECT role FROM workspace_members "
            "WHERE workspace_id = ? AND user_id = ?",
            (ws_id, int(user_id or 0))).fetchone()
        if row is None:
            return False, ws_id
        from backend.workspaces import role_allows
        return role_allows(row[0], action), ws_id

    def _default_write_workspace(self, conn, user_id):
        """Personal workspace fallback for new rows written without context."""
        if user_id is None:
            return None
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        if uid < 0:
            return None
        return self._personal_workspace_id(conn, uid)

    def migrate(self, conn):
        """Apply SCHEMA statements in order exactly once (additive, idempotent).

        ``schema_migrations`` records each applied statement number, so the
        runner can be verified from an empty database and re-run safely.
        """
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
        for i, stmt in enumerate(schema_statements(), start=1):
            if i in done:
                continue
            conn.execute(stmt)
            conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (i,))

    @staticmethod
    def _migrate_user_columns(conn):
        """Upgrade pre-auth databases in place (data preserved, owner = user 0
        until the first registered user claims it in create_user)."""
        def cols(table):
            return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]

        if "user_id" not in cols("watchlist"):
            conn.execute("ALTER TABLE watchlist RENAME TO watchlist_old")
            conn.execute(
                "CREATE TABLE watchlist (user_id INTEGER NOT NULL DEFAULT 0, "
                "symbol TEXT NOT NULL, added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "PRIMARY KEY (user_id, symbol))")
            conn.execute(
                "INSERT OR IGNORE INTO watchlist (user_id, symbol, added_at) "
                "SELECT 0, symbol, added_at FROM watchlist_old")
            conn.execute("DROP TABLE watchlist_old")
        if "user_id" not in cols("holdings"):
            conn.execute("ALTER TABLE holdings RENAME TO holdings_old")
            conn.execute(
                "CREATE TABLE holdings (user_id INTEGER NOT NULL DEFAULT 0, "
                "symbol TEXT NOT NULL, qty REAL NOT NULL CHECK (qty > 0), "
                "avg_buy_price REAL NOT NULL CHECK (avg_buy_price > 0), "
                "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "PRIMARY KEY (user_id, symbol))")
            conn.execute(
                "INSERT OR IGNORE INTO holdings (user_id, symbol, qty, avg_buy_price, updated_at) "
                "SELECT 0, symbol, qty, avg_buy_price, updated_at FROM holdings_old")
            conn.execute("DROP TABLE holdings_old")
        if "session_version" not in cols("users"):
            conn.execute(
                "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1")
        for _col, _typ in (("totp_secret_enc", "TEXT"),
                           ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
                           ("totp_last_step", "INTEGER NOT NULL DEFAULT 0")):
            if _col not in cols("users"):
                conn.execute(f"ALTER TABLE users ADD COLUMN {_col} {_typ}")
        for _col, _typ in (("closed_trades", "INTEGER"), ("win_rate_pct", "REAL"),
                           ("avg_win_pct", "REAL"), ("avg_loss_pct", "REAL"),
                           ("sharpe_ratio", "REAL"), ("sortino_ratio", "REAL"),
                           ("cagr_pct", "REAL"), ("exposure_pct", "REAL"),
                           ("max_dd_duration_bars", "INTEGER")):
            if _col not in cols("saved_backtests"):
                conn.execute(
                    f"ALTER TABLE saved_backtests ADD COLUMN {_col} {_typ}")
        if "strategy" not in cols("saved_backtests"):
            conn.execute(
                "ALTER TABLE saved_backtests ADD COLUMN strategy TEXT NOT NULL DEFAULT 'sma'")
        if "bought_at" not in cols("holdings"):
            conn.execute(
                "ALTER TABLE holdings ADD COLUMN bought_at TEXT NOT NULL DEFAULT ''")
        if "user_id" not in cols("alerts"):
            conn.execute(
                "ALTER TABLE alerts ADD COLUMN user_id INTEGER NOT NULL DEFAULT 0")
        _alert_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='alerts'"
        ).fetchone()
        if _alert_sql and "'trailing'" not in (_alert_sql[0] or ""):
            # Recreate with the wider CHECK constraint, preserving rows.
            _old_cols = [c for c in (
                "id", "symbol", "condition", "target_price", "note", "user_id",
                "active", "triggered_at", "triggered_price", "created_at")
                if c in cols("alerts")]
            conn.execute("ALTER TABLE alerts RENAME TO alerts_old")
            conn.execute(
                "CREATE TABLE alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "symbol TEXT NOT NULL, "
                "condition TEXT NOT NULL CHECK (condition IN ('above', 'below', 'trailing')), "
                "target_price REAL NOT NULL CHECK (target_price > 0), "
                "note TEXT NOT NULL DEFAULT '', user_id INTEGER NOT NULL DEFAULT 0, "
                "trailing_pct REAL, peak_price REAL, "
                "active INTEGER NOT NULL DEFAULT 1, triggered_at TEXT, "
                "triggered_price REAL, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            collist = ", ".join(_old_cols)
            conn.execute(
                f"INSERT OR IGNORE INTO alerts ({collist}) "
                f"SELECT {collist} FROM alerts_old")
            conn.execute("DROP TABLE alerts_old")
        elif "trailing_pct" not in cols("alerts"):
            conn.execute("ALTER TABLE alerts ADD COLUMN trailing_pct REAL")
            conn.execute("ALTER TABLE alerts ADD COLUMN peak_price REAL")
        _fund_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='fundamental_alerts'"
        ).fetchone()
        if _fund_sql and "'recommendation'" not in (_fund_sql[0] or ""):
            # Recreate with the wider metric CHECK constraint, preserving rows.
            _old_fcols = [c for c in (
                "id", "user_id", "symbol", "metric", "threshold", "direction",
                "active", "last_value", "triggered_at", "created_at")
                if c in cols("fundamental_alerts")]
            conn.execute("ALTER TABLE fundamental_alerts RENAME TO fundamental_alerts_old")
            conn.execute(
                "CREATE TABLE fundamental_alerts ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "user_id INTEGER NOT NULL DEFAULT 0, symbol TEXT NOT NULL, "
                "metric TEXT NOT NULL CHECK (metric IN ('pe', 'target_upside', 'recommendation', 'rsi', 'mtf_score', 'news_sentiment', 'iv_percentile')), "
                "threshold REAL NOT NULL, "
                "direction TEXT NOT NULL CHECK (direction IN ('above', 'below')), "
                "active INTEGER NOT NULL DEFAULT 1, last_value REAL, "
                "triggered_at TEXT, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            _fcollist = ", ".join(_old_fcols)
            conn.execute(
                f"INSERT OR IGNORE INTO fundamental_alerts ({_fcollist}) "
                f"SELECT {_fcollist} FROM fundamental_alerts_old")
            conn.execute("DROP TABLE fundamental_alerts_old")
        if "user_id" not in cols("prediction_log"):
            had_rel = "relative_change_pct" in cols("prediction_log")
            conn.execute("ALTER TABLE prediction_log RENAME TO prediction_log_old")
            conn.execute(
                "CREATE TABLE prediction_log (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "symbol TEXT NOT NULL, as_of_date TEXT NOT NULL, horizon_days INTEGER NOT NULL, "
                "base_price REAL NOT NULL, predicted_price REAL NOT NULL, "
                "signal TEXT NOT NULL DEFAULT '', confidence TEXT NOT NULL DEFAULT '', "
                "source TEXT NOT NULL DEFAULT 'live', user_id INTEGER NOT NULL DEFAULT 0, "
                "relative_change_pct REAL, relative_signal TEXT, "
                "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "UNIQUE (user_id, symbol, as_of_date, horizon_days))")
            if had_rel:
                conn.execute(
                    "INSERT OR IGNORE INTO prediction_log (symbol, as_of_date, horizon_days, "
                    "base_price, predicted_price, signal, confidence, source, user_id, "
                    "relative_change_pct, relative_signal, created_at) "
                    "SELECT symbol, as_of_date, horizon_days, base_price, predicted_price, "
                    "signal, confidence, source, 0, relative_change_pct, relative_signal, "
                    "created_at FROM prediction_log_old")
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO prediction_log (symbol, as_of_date, horizon_days, "
                    "base_price, predicted_price, signal, confidence, source, user_id, created_at) "
                    "SELECT symbol, as_of_date, horizon_days, base_price, predicted_price, "
                    "signal, confidence, source, 0, created_at FROM prediction_log_old")
            conn.execute("DROP TABLE prediction_log_old")
        if "relative_change_pct" not in cols("prediction_log"):
            conn.execute(
                "ALTER TABLE prediction_log ADD COLUMN relative_change_pct REAL")
            conn.execute(
                "ALTER TABLE prediction_log ADD COLUMN relative_signal TEXT")

    @contextmanager
    def _connect(self):
        # NOTE: sqlite3's own context manager commits but does NOT close;
        # explicitly close so handles don't leak (Windows file locks).
        conn = sqlite3.connect(self.path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.row_factory = sqlite3.Row
        try:
            threshold_ms = float(os.environ.get("STOCK_SLOW_QUERY_MS", "0") or 0)
        except ValueError:
            threshold_ms = 0.0
        try:
            yield (_SlowQueryLoggingConnection(conn, threshold_ms)
                   if threshold_ms > 0 else conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -- users ---------------------------------------------------------------
    def create_user(self, username, password_hash):
        """Create a user; the first user claims any legacy (user_id=0) data."""
        with self._connect() as conn:
            first = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            cur = conn.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, password_hash))
            uid = cur.lastrowid
            ws_cur = conn.execute(
                "INSERT INTO workspaces (name, owner_id) VALUES ('Personal', ?)",
                (uid,))
            ws_id = ws_cur.lastrowid
            conn.execute(
                "INSERT INTO workspace_members (workspace_id, user_id, role) "
                "VALUES (?, ?, 'admin')", (ws_id, uid))
            if first:
                for table in ("watchlist", "holdings", "alerts", "prediction_log"):
                    conn.execute(
                        f"UPDATE {table} SET user_id = ?, workspace_id = ? "
                        "WHERE user_id = 0", (uid, ws_id))
        return uid

    def get_user_by_name(self, username):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, password_hash, session_version FROM users "
                "WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None

    def set_password(self, user_id, password_hash):
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (password_hash, user_id))

    def bump_session_version(self, user_id):
        with self._connect() as conn:
            conn.execute(
                "UPDATE users SET session_version = session_version + 1 WHERE id = ?",
                (user_id,))
            row = conn.execute(
                "SELECT session_version FROM users WHERE id = ?", (user_id,)).fetchone()
        return row[0] if row else None

    def delete_user(self, user_id):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM watchlist_group_members WHERE group_id IN "
                "(SELECT id FROM watchlist_groups WHERE user_id = ?)", (user_id,))
            for table in ("watchlist_groups", "watchlist", "holdings", "alerts",
                          "notifications", "pending_digest", "screener_presets",
                          "user_settings", "signal_state", "api_keys",
                          "analyst_target_state", "prediction_state",
                          "fundamental_alerts", "formula_alerts", "saved_backtests",
                          "push_subscriptions", "paper_trades",
                          "prediction_log", "digest_snapshots", "audit_log"):
                conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))

    def users(self):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, username FROM users ORDER BY id")]

    def get_user(self, user_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, session_version FROM users WHERE id = ?",
                (user_id,)).fetchone()
        return dict(row) if row else None

    # -- TOTP two-factor authentication --------------------------------------
    def user_mfa(self, user_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT totp_secret_enc, totp_enabled, totp_last_step "
                "FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return None
        return {
            "secret_enc": row["totp_secret_enc"],
            "enabled": bool(row["totp_enabled"]),
            "last_step": int(row["totp_last_step"] or 0),
        }

    def set_user_mfa_secret(self, user_id, secret_enc):
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE users SET totp_secret_enc = ?, totp_enabled = 0, "
                "totp_last_step = 0 WHERE id = ?", (secret_enc, user_id))
            return cur.rowcount > 0

    def enable_user_mfa(self, user_id, last_step=0):
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE users SET totp_enabled = 1, totp_last_step = ? "
                "WHERE id = ?", (int(last_step or 0), user_id))
            return cur.rowcount > 0

    def record_user_mfa_step(self, user_id, step):
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE users SET totp_last_step = ? "
                "WHERE id = ? AND totp_last_step < ?",
                (int(step), user_id, int(step)))
            return cur.rowcount > 0

    def disable_user_mfa(self, user_id):
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE users SET totp_secret_enc = NULL, totp_enabled = 0, "
                "totp_last_step = 0 WHERE id = ?", (user_id,))
            return cur.rowcount > 0

    # -- watchlist -------------------------------------------------------
    def watchlist(self, user_id=0, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                return [r["symbol"] for r in conn.execute(
                    "SELECT symbol FROM watchlist WHERE workspace_id = ? "
                    "GROUP BY symbol ORDER BY MIN(added_at), symbol", (ws_id,))]
            return [r["symbol"] for r in conn.execute(
                "SELECT symbol FROM watchlist WHERE user_id = ? "
                "ORDER BY added_at, symbol", (user_id,))]

    def watchlist_add(self, symbol, user_id=0, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            if ws_id is not None:
                exists = conn.execute(
                    "SELECT 1 FROM watchlist WHERE workspace_id = ? AND symbol = ?",
                    (ws_id, symbol)).fetchone()
                if exists:
                    return True
                conn.execute(
                    "INSERT OR IGNORE INTO watchlist (user_id, symbol, workspace_id) "
                    "VALUES (?, ?, ?)", (user_id, symbol, ws_id))
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO watchlist (user_id, symbol) VALUES (?, ?)",
                    (user_id, symbol))
        return True

    def watchlist_remove(self, symbol, user_id=0, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM watchlist WHERE workspace_id = ? AND symbol = ?",
                    (ws_id, symbol))
                return True
            conn.execute(
                "DELETE FROM watchlist WHERE user_id = ? AND symbol = ?",
                (user_id, symbol))
        return True

    # -- portfolio ---------------------------------------------------------
    def holdings(self, user_id=0, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                rows = [dict(r) for r in conn.execute(
                    "SELECT symbol, qty, avg_buy_price, bought_at FROM holdings "
                    "WHERE workspace_id = ? ORDER BY symbol", (ws_id,))]
                seen, out = set(), []
                for r in rows:
                    if r["symbol"] not in seen:
                        seen.add(r["symbol"])
                        out.append(r)
                return out
            return [dict(r) for r in conn.execute(
                "SELECT symbol, qty, avg_buy_price, bought_at FROM holdings "
                "WHERE user_id = ? ORDER BY symbol", (user_id,))]

    def holding_add(self, symbol, qty, buy_price, user_id=0, workspace_id=None):
        """Insert a holding, or average it into an existing one."""
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                row = conn.execute(
                    "SELECT qty, avg_buy_price FROM holdings "
                    "WHERE workspace_id = ? AND symbol = ? LIMIT 1",
                    (ws_id, symbol)).fetchone()
            else:
                ws_id = self._default_write_workspace(conn, user_id)
                if ws_id is not None:
                    row = conn.execute(
                        "SELECT qty, avg_buy_price FROM holdings "
                        "WHERE workspace_id = ? AND symbol = ? LIMIT 1",
                        (ws_id, symbol)).fetchone()
                else:
                    row = conn.execute(
                        "SELECT qty, avg_buy_price FROM holdings "
                        "WHERE user_id = ? AND symbol = ?", (user_id, symbol)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO holdings (user_id, symbol, qty, avg_buy_price, "
                    "bought_at, workspace_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, symbol, qty, buy_price, date.today().isoformat(), ws_id))
            else:
                total_qty = row["qty"] + qty
                avg = (row["qty"] * row["avg_buy_price"] + qty * buy_price) / total_qty
                if ws_id is not None:
                    conn.execute(
                        "UPDATE holdings SET qty = ?, avg_buy_price = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE workspace_id = ? AND symbol = ?",
                        (total_qty, round(avg, 4), ws_id, symbol))
                else:
                    conn.execute(
                        "UPDATE holdings SET qty = ?, avg_buy_price = ?, "
                        "updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND symbol = ?",
                        (total_qty, round(avg, 4), user_id, symbol))
        return True

    def holding_remove(self, symbol, user_id=0, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM holdings WHERE workspace_id = ? AND symbol = ?",
                    (ws_id, symbol))
                return True
            conn.execute(
                "DELETE FROM holdings WHERE user_id = ? AND symbol = ?",
                (user_id, symbol))
        return True

    # -- alerts ------------------------------------------------------------
    _ALERT_COLS = ("id, symbol, condition, target_price, note, user_id, "
                   "trailing_pct, peak_price, active, "
                   "triggered_at, triggered_price, created_at, workspace_id")

    def alerts(self, active_only=False, user_id=None, workspace_id=None):
        clauses, params = [], []
        if active_only:
            clauses.append("active = 1")
        sql = f"SELECT {self._ALERT_COLS} FROM alerts"
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                clauses.append("workspace_id = ?")
                params.append(ws_id)
            elif user_id is not None:
                clauses.append("user_id = ?")
                params.append(user_id)
            if clauses:
                sql += " WHERE " + " AND ".join(clauses)
            sql += " ORDER BY active DESC, created_at DESC, id DESC"
            rows = [dict(r) for r in conn.execute(sql, params)]
        for r in rows:
            r["active"] = bool(r["active"])
        return rows

    def alert_add(self, symbol, condition, target_price, note="", user_id=0,
                  trailing_pct=None, peak_price=None, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO alerts (symbol, condition, target_price, note, user_id, "
                "trailing_pct, peak_price, workspace_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (symbol, condition, target_price, note, user_id,
                 trailing_pct, peak_price, ws_id))
            alert_id = cur.lastrowid
        return self.alert(alert_id)

    def alert_update_peak(self, alert_id, peak_price, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "UPDATE alerts SET peak_price = ? "
                    "WHERE id = ? AND workspace_id = ?",
                    (peak_price, alert_id, ws_id))
                return True
            conn.execute(
                "UPDATE alerts SET peak_price = ? WHERE id = ?",
                (peak_price, alert_id))
        return True

    def alert(self, alert_id, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    f"SELECT {self._ALERT_COLS} FROM alerts "
                    "WHERE id = ? AND workspace_id = ?",
                    (alert_id, ws_id)).fetchone()
            else:
                row = conn.execute(
                    f"SELECT {self._ALERT_COLS} FROM alerts WHERE id = ?",
                    (alert_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["active"] = bool(out["active"])
        return out

    def alert_remove(self, alert_id, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM alerts WHERE id = ? AND workspace_id = ?",
                    (alert_id, ws_id))
                return True
            conn.execute("DELETE FROM alerts WHERE id = ?", (alert_id,))
        return True

    def alert_mark_triggered(self, alert_id, price, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "UPDATE alerts SET active = 0, triggered_at = CURRENT_TIMESTAMP, "
                    "triggered_price = ? WHERE id = ? AND workspace_id = ?",
                    (price, alert_id, ws_id))
                return True
            conn.execute(
                "UPDATE alerts SET active = 0, triggered_at = CURRENT_TIMESTAMP, "
                "triggered_price = ? WHERE id = ?", (price, alert_id))
        return True

    def alert_deactivate(self, alert_id, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "UPDATE alerts SET active = 0 "
                    "WHERE id = ? AND workspace_id = ?", (alert_id, ws_id))
                return True
            conn.execute("UPDATE alerts SET active = 0 WHERE id = ?", (alert_id,))
        return True

    # -- prediction log -----------------------------------------------------
    def log_predictions(self, rows, workspace_id=None):
        with self._connect() as conn:
            scoped_rows = []
            for r in rows:
                row = {**r, "user_id": r.get("user_id", 0),
                       "relative_change_pct": r.get("relative_change_pct"),
                       "relative_signal": r.get("relative_signal")}
                ws_id = row.get("workspace_id")
                if ws_id is None:
                    ws_id = workspace_id
                if ws_id is not None:
                    allowed, ws_id = self._check_workspace(
                        conn, ws_id, row["user_id"], "edit_data")
                    if not allowed:
                        continue
                else:
                    uid = row["user_id"]
                    if uid not in (0, -1):
                        ws_id = self._default_write_workspace(conn, uid)
                row["workspace_id"] = ws_id
                scoped_rows.append(row)
            if scoped_rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO prediction_log "
                    "(symbol, as_of_date, horizon_days, base_price, predicted_price, "
                    "signal, confidence, source, user_id, relative_change_pct, "
                    "relative_signal, workspace_id) VALUES "
                    "(:symbol, :as_of_date, :horizon_days, :base_price, "
                    ":predicted_price, :signal, :confidence, :source, :user_id, "
                    ":relative_change_pct, :relative_signal, :workspace_id)",
                    scoped_rows)

    def prediction_log(self, user_id=None, workspace_id=None):
        """Rows visible to a user/workspace.

        Legacy user callers see their own live rows plus shared legacy(0) and
        system(-1) rows. Workspace callers see the workspace's rows plus the
        same shared system rows. Both None returns every row.
        """
        sql = ("SELECT symbol, as_of_date, horizon_days, base_price, "
               "predicted_price, signal, confidence, source, user_id, "
               "relative_change_pct, relative_signal "
               "FROM prediction_log")
        params = ()
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                sql += (" WHERE (workspace_id = ? OR "
                        "(workspace_id IS NULL AND user_id IN (0, -1)))")
                params = (ws_id,)
            elif user_id is not None:
                sql += " WHERE user_id IN (?, 0, -1)"
                params = (user_id,)
            sql += " ORDER BY as_of_date, symbol, horizon_days"
            return [dict(r) for r in conn.execute(sql, params)]

    def clear_backfill(self):
        """Delete backfilled rows (live rows are kept) - used to re-score
        history after a model change."""
        with self._connect() as conn:
            conn.execute("DELETE FROM prediction_log WHERE source = 'backfill'")

    def prediction_log_count(self, user_id=None, workspace_id=None):
        sql = "SELECT COUNT(*) FROM prediction_log"
        params = ()
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return 0
                sql += (" WHERE (workspace_id = ? OR "
                        "(workspace_id IS NULL AND user_id IN (0, -1)))")
                params = (ws_id,)
            elif user_id is not None:
                sql += " WHERE user_id IN (?, 0, -1)"
                params = (user_id,)
            return conn.execute(sql, params).fetchone()[0]

    # -- digest snapshots -----------------------------------------------------
    def save_digest_snapshot(self, user_id, horizon_days, payload,
                             workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO digest_snapshots "
                "(user_id, horizon_days, payload, workspace_id) "
                "VALUES (?, ?, ?, ?)",
                (user_id, horizon_days, json.dumps(payload), ws_id))
            snap_id = cur.lastrowid
        return self.digest_snapshot(snap_id)

    def digest_snapshot(self, snap_id, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT id, user_id, horizon_days, payload, created_at "
                    "FROM digest_snapshots WHERE id = ? AND workspace_id = ?",
                    (snap_id, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, user_id, horizon_days, payload, created_at "
                    "FROM digest_snapshots WHERE id = ?", (snap_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["payload"] = json.loads(out["payload"])
        return out

    def digest_snapshots(self, user_id, limit=10, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, user_id, horizon_days, payload, created_at "
                    "FROM digest_snapshots WHERE workspace_id = ? "
                    "ORDER BY id DESC LIMIT ?", (ws_id, limit))]
            else:
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, user_id, horizon_days, payload, created_at "
                    "FROM digest_snapshots WHERE user_id = ? "
                    "ORDER BY id DESC LIMIT ?", (user_id, limit))]
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return rows

    # -- notifications ---------------------------------------------------------
    def add_notification(self, user_id, kind, title, body="", link=""):
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO notifications (user_id, kind, title, body, link) "
                "VALUES (?, ?, ?, ?, ?)", (user_id, kind, title, body, link))
            nid = cur.lastrowid
        return self.notification(nid)

    def notification(self, nid):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, user_id, kind, title, body, link, read_at, created_at "
                "FROM notifications WHERE id = ?", (nid,)).fetchone()
        return dict(row) if row else None

    def notifications(self, user_id, unread_only=False, limit=50, offset=0):
        sql = ("SELECT id, kind, title, body, link, read_at, created_at "
               "FROM notifications WHERE user_id = ?")
        params = [user_id]
        if unread_only:
            sql += " AND read_at IS NULL"
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params)]

    def count_notifications(self, user_id, unread_only=False):
        sql = "SELECT COUNT(*) FROM notifications WHERE user_id = ?"
        if unread_only:
            sql += " AND read_at IS NULL"
        with self._connect() as conn:
            return conn.execute(sql, (user_id,)).fetchone()[0]

    def unread_notification_count(self, user_id):
        with self._connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE user_id = ? "
                "AND read_at IS NULL", (user_id,)).fetchone()[0]

    def mark_notification_read(self, nid, user_id):
        with self._connect() as conn:
            conn.execute(
                "UPDATE notifications SET read_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND user_id = ?", (nid, user_id))

    def mark_all_notifications_read(self, user_id):
        with self._connect() as conn:
            conn.execute(
                "UPDATE notifications SET read_at = CURRENT_TIMESTAMP "
                "WHERE user_id = ? AND read_at IS NULL", (user_id,))

    # -- screener presets -------------------------------------------------------
    def presets(self, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, name, params, created_at FROM screener_presets "
                    "WHERE workspace_id = ? ORDER BY name", (ws_id,))]
            else:
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, name, params, created_at FROM screener_presets "
                    "WHERE user_id = ? ORDER BY name", (user_id,))]
        for r in rows:
            r["params"] = json.loads(r["params"])
        return rows

    def save_preset(self, user_id, name, params, workspace_id=None):
        payload = json.dumps(params)
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
                existing = conn.execute(
                    "SELECT id FROM screener_presets "
                    "WHERE workspace_id = ? AND name = ?", (ws_id, name)).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE screener_presets SET params = ? WHERE id = ?",
                        (payload, existing[0]))
                else:
                    conn.execute(
                        "INSERT INTO screener_presets "
                        "(user_id, name, params, workspace_id) VALUES (?, ?, ?, ?)",
                        (user_id, name, payload, ws_id))
            else:
                ws_id = self._default_write_workspace(conn, user_id)
                if ws_id is not None:
                    existing = conn.execute(
                        "SELECT id FROM screener_presets "
                        "WHERE workspace_id = ? AND name = ?",
                        (ws_id, name)).fetchone()
                    if existing:
                        conn.execute(
                            "UPDATE screener_presets SET params = ? WHERE id = ?",
                            (payload, existing[0]))
                    else:
                        conn.execute(
                            "INSERT INTO screener_presets "
                            "(user_id, name, params, workspace_id) VALUES (?, ?, ?, ?)",
                            (user_id, name, payload, ws_id))
                else:
                    conn.execute(
                        "INSERT INTO screener_presets (user_id, name, params) "
                        "VALUES (?, ?, ?) ON CONFLICT(user_id, name) DO UPDATE "
                        "SET params = excluded.params",
                        (user_id, name, payload))
        rows = self.presets(user_id, workspace_id=workspace_id)
        return next((p for p in rows if p["name"] == name), None)

    def delete_preset(self, preset_id, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM screener_presets WHERE id = ? AND workspace_id = ?",
                    (preset_id, ws_id))
                return True
            conn.execute(
                "DELETE FROM screener_presets WHERE id = ? AND user_id = ?",
                (preset_id, user_id))
        return True

    # -- API keys ---------------------------------------------------------------
    def create_api_key(self, user_id, name, key_hash, prefix):
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO api_keys (user_id, name, key_hash, prefix) "
                "VALUES (?, ?, ?, ?)", (user_id, name, key_hash, prefix))
            kid = cur.lastrowid
        return self.api_key(kid)

    def api_key(self, kid):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, user_id, name, key_hash, prefix, created_at, last_used_at "
                "FROM api_keys WHERE id = ?", (kid,)).fetchone()
        return dict(row) if row else None

    def api_key_by_hash(self, key_hash):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, user_id, name, key_hash, prefix, created_at, last_used_at "
                "FROM api_keys WHERE key_hash = ?", (key_hash,)).fetchone()
        return dict(row) if row else None

    def api_keys(self, user_id):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, name, prefix, created_at, last_used_at FROM api_keys "
                "WHERE user_id = ? ORDER BY id", (user_id,))]

    def delete_api_key(self, kid, user_id):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM api_keys WHERE id = ? AND user_id = ?", (kid, user_id))

    def consume_api_quota(self, key_id, day, limit):
        """Atomically count one request for a key/day. Returns (allowed, used)."""
        limit = max(0, int(limit))
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO api_key_usage (key_id, day, used) VALUES (?, ?, 1) "
                "ON CONFLICT(key_id, day) DO UPDATE SET used = used + 1 "
                "WHERE api_key_usage.used < ?",
                (int(key_id), str(day), limit))
            allowed = cur.rowcount > 0
            row = conn.execute(
                "SELECT used FROM api_key_usage WHERE key_id = ? AND day = ?",
                (int(key_id), str(day))).fetchone()
        return allowed, (row[0] if row else 0)
    # -- workspaces & roles ----------------------------------------------------
    def create_workspace(self, owner_id, name):
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO workspaces (name, owner_id) VALUES (?, ?)",
                (str(name)[:80], int(owner_id or 0)))
            ws_id = cur.lastrowid
            conn.execute(
                "INSERT INTO workspace_members (workspace_id, user_id, role) "
                "VALUES (?, ?, 'admin')", (ws_id, int(owner_id or 0)))
        return self.workspace(ws_id)

    def workspace(self, ws_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, name, owner_id, created_at FROM workspaces WHERE id = ?",
                (int(ws_id),)).fetchone()
        return dict(row) if row else None

    def workspaces_for_user(self, user_id):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT w.id, w.name, w.owner_id, w.created_at, m.role "
                "FROM workspaces w JOIN workspace_members m ON m.workspace_id = w.id "
                "WHERE m.user_id = ? ORDER BY w.id", (int(user_id or 0),)).fetchall()
        return [dict(r) for r in rows]

    def workspace_member(self, ws_id, user_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT workspace_id, user_id, role, joined_at "
                "FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                (int(ws_id), int(user_id or 0))).fetchone()
        return dict(row) if row else None

    def workspace_members(self, ws_id):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT m.user_id, u.username, m.role, m.joined_at "
                "FROM workspace_members m LEFT JOIN users u ON u.id = m.user_id "
                "WHERE m.workspace_id = ? ORDER BY m.user_id", (int(ws_id),)).fetchall()
        return [dict(r) for r in rows]

    def add_workspace_member(self, ws_id, user_id, role="viewer"):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO workspace_members (workspace_id, user_id, role) "
                "VALUES (?, ?, ?) ON CONFLICT(workspace_id, user_id) "
                "DO UPDATE SET role = excluded.role",
                (int(ws_id), int(user_id), str(role)))

    def set_member_role(self, ws_id, user_id, role):
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE workspace_members SET role = ? WHERE workspace_id = ? AND user_id = ?",
                (str(role), int(ws_id), int(user_id)))
            return cur.rowcount > 0

    def remove_workspace_member(self, ws_id, user_id):
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                (int(ws_id), int(user_id)))
            return cur.rowcount > 0

    def create_workspace_invite(self, ws_id, role="viewer", email="",
                                invited_by=0, ttl_hours=72):
        import secrets
        from datetime import datetime, timedelta
        token = secrets.token_urlsafe(24)
        expires = (datetime.now() + timedelta(hours=int(ttl_hours))).isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO workspace_invites (token, workspace_id, email, role, "
                "invited_by, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                (token, int(ws_id), str(email or "")[:120], str(role),
                 int(invited_by or 0), expires))
        return {"token": token, "workspace_id": int(ws_id), "role": str(role),
                "email": str(email or ""), "expires_at": expires}

    def workspace_invite(self, token):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT token, workspace_id, email, role, invited_by, created_at, "
                "expires_at, accepted_at, accepted_by FROM workspace_invites "
                "WHERE token = ?", (str(token),)).fetchone()
        return dict(row) if row else None

    def accept_workspace_invite(self, token, user_id):
        from datetime import datetime
        inv = self.workspace_invite(token)
        if inv is None:
            return None
        if inv["accepted_at"]:
            raise ValueError("Invite already accepted")
        if inv["expires_at"] and inv["expires_at"] < datetime.now().isoformat(timespec="seconds"):
            raise ValueError("Invite expired")
        # Never downgrade an existing membership (e.g. an admin accepting an
        # editor invite): join only if the user is not already a member.
        existing = self.workspace_member(inv["workspace_id"], user_id)
        if existing is None:
            self.add_workspace_member(inv["workspace_id"], user_id, inv["role"])
        with self._connect() as conn:
            conn.execute(
                "UPDATE workspace_invites SET accepted_at = ?, accepted_by = ? "
                "WHERE token = ? AND accepted_at IS NULL",
                (datetime.now().isoformat(timespec="seconds"), int(user_id or 0), token))
        return self.workspace_member(inv["workspace_id"], user_id)

    def default_workspace_for(self, user_id):
        """First workspace for the user, creating a personal one if needed."""
        rows = self.workspaces_for_user(user_id)
        if rows:
            return rows[0]
        return self.create_workspace(user_id, "Personal")

    # -- external OAuth/OIDC identity links ------------------------------------
    def oauth_account(self, provider, sub):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT provider, sub, user_id, email, linked_at FROM oauth_accounts "
                "WHERE provider = ? AND sub = ?", (str(provider), str(sub))).fetchone()
        return dict(row) if row else None

    def link_oauth_account(self, provider, sub, user_id, email=""):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO oauth_accounts (provider, sub, user_id, email) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(provider, sub) DO UPDATE SET "
                "user_id = excluded.user_id, email = excluded.email",
                (str(provider), str(sub), int(user_id), str(email or "")[:200]))
        return self.oauth_account(provider, sub)

    def oauth_accounts_for_user(self, user_id):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT provider, sub, email, linked_at FROM oauth_accounts "
                "WHERE user_id = ? ORDER BY provider", (int(user_id),))]

    def unlink_oauth_account(self, provider, user_id):
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM oauth_accounts WHERE provider = ? AND user_id = ?",
                (str(provider), int(user_id)))
            return cur.rowcount > 0

    def claim_stripe_event(self, event_id, event_type=""):
        """Return True if the event is new; False when already processed."""
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO stripe_webhook_events (event_id, event_type) "
                "VALUES (?, ?)", (str(event_id), str(event_type or "")))
            return cur.rowcount > 0

    # -- plans & subscriptions -------------------------------------------------
    def upsert_plan(self, plan_id, name, price_usd, max_alerts, max_api_keys):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO plans (id, name, price_usd, max_alerts, max_api_keys) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "name = excluded.name, price_usd = excluded.price_usd, "
                "max_alerts = excluded.max_alerts, max_api_keys = excluded.max_api_keys",
                (str(plan_id), str(name), float(price_usd), int(max_alerts),
                 int(max_api_keys)))

    def get_plan(self, plan_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, name, price_usd, max_alerts, max_api_keys FROM plans "
                "WHERE id = ?", (str(plan_id),)).fetchone()
        return dict(row) if row else None

    def get_subscription(self, user_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT user_id, plan_id, status, stripe_customer_id, "
                "stripe_subscription_id, updated_at FROM subscriptions "
                "WHERE user_id = ?", (int(user_id or 0),)).fetchone()
        return dict(row) if row else None

    def get_subscription_by_stripe(self, stripe_subscription_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT user_id, plan_id, status FROM subscriptions "
                "WHERE stripe_subscription_id = ?",
                (str(stripe_subscription_id),)).fetchone()
        return dict(row) if row else None

    def set_subscription(self, user_id, plan_id, status="active",
                         stripe_customer_id=None, stripe_subscription_id=None):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO subscriptions (user_id, plan_id, status, "
                "stripe_customer_id, stripe_subscription_id) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET plan_id = excluded.plan_id, "
                "status = excluded.status, "
                "stripe_customer_id = COALESCE(excluded.stripe_customer_id, subscriptions.stripe_customer_id), "
                "stripe_subscription_id = COALESCE(excluded.stripe_subscription_id, subscriptions.stripe_subscription_id), "
                "updated_at = CURRENT_TIMESTAMP",
                (int(user_id or 0), str(plan_id), str(status),
                 stripe_customer_id, stripe_subscription_id))

    def touch_api_key(self, kid):
        with self._connect() as conn:
            conn.execute(
                "UPDATE api_keys SET last_used_at = CURRENT_TIMESTAMP WHERE id = ?",
                (kid,))

    # -- watchlist groups ---------------------------------------------------------
    def create_group(self, user_id, name, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO watchlist_groups (user_id, name, workspace_id) "
                "VALUES (?, ?, ?)", (user_id, name, ws_id))
            gid = cur.lastrowid
        return self.group(gid, user_id, workspace_id=workspace_id)

    def group(self, group_id, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT id, name, created_at FROM watchlist_groups "
                    "WHERE id = ? AND workspace_id = ?",
                    (group_id, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, name, created_at FROM watchlist_groups "
                    "WHERE id = ? AND user_id = ?", (group_id, user_id)).fetchone()
            if row is None:
                return None
            symbols = [r[0] for r in conn.execute(
                "SELECT symbol FROM watchlist_group_members WHERE group_id = ? "
                "ORDER BY symbol", (group_id,))]
        return {**dict(row), "symbols": symbols}

    def groups(self, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM watchlist_groups WHERE workspace_id = ? "
                    "ORDER BY name", (ws_id,))]
            else:
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM watchlist_groups WHERE user_id = ? ORDER BY name",
                    (user_id,))]
        return [self.group(gid, user_id, workspace_id=workspace_id) for gid in ids]

    def group_add_member(self, group_id, user_id, symbol, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                exists = conn.execute(
                    "SELECT 1 FROM watchlist_groups "
                    "WHERE id = ? AND workspace_id = ?", (group_id, ws_id)).fetchone()
            else:
                exists = conn.execute(
                    "SELECT 1 FROM watchlist_groups WHERE id = ? AND user_id = ?",
                    (group_id, user_id)).fetchone()
            if not exists:
                return False
            conn.execute(
                "INSERT OR IGNORE INTO watchlist_group_members (group_id, symbol) "
                "VALUES (?, ?)", (group_id, symbol))
        return True

    def group_remove_member(self, group_id, user_id, symbol, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM watchlist_group_members WHERE group_id = ? "
                    "AND symbol = ? AND group_id IN "
                    "(SELECT id FROM watchlist_groups WHERE workspace_id = ?)",
                    (group_id, symbol, ws_id))
                return True
            conn.execute(
                "DELETE FROM watchlist_group_members WHERE group_id = ? AND symbol = ? "
                "AND group_id IN (SELECT id FROM watchlist_groups WHERE user_id = ?)",
                (group_id, symbol, user_id))
        return True

    def delete_group(self, group_id, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM watchlist_group_members WHERE group_id = ? AND "
                    "group_id IN (SELECT id FROM watchlist_groups "
                    "WHERE workspace_id = ?)", (group_id, ws_id))
                conn.execute(
                    "DELETE FROM watchlist_groups WHERE id = ? AND workspace_id = ?",
                    (group_id, ws_id))
                return True
            conn.execute(
                "DELETE FROM watchlist_group_members WHERE group_id = ? AND "
                "group_id IN (SELECT id FROM watchlist_groups WHERE user_id = ?)",
                (group_id, user_id))
            conn.execute(
                "DELETE FROM watchlist_groups WHERE id = ? AND user_id = ?",
                (group_id, user_id))
        return True

    # -- signal state (for flip alerts) -----------------------------------------
    def signal_state(self, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return {}
                return {r["symbol"]: r["signal"] for r in conn.execute(
                    "SELECT symbol, signal FROM signal_state "
                    "WHERE workspace_id = ?", (ws_id,))}
            return {r["symbol"]: r["signal"] for r in conn.execute(
                "SELECT symbol, signal FROM signal_state WHERE user_id = ?",
                (user_id,))}

    def set_signal_state(self, user_id, symbol, signal, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                exists = conn.execute(
                    "SELECT 1 FROM signal_state "
                    "WHERE workspace_id = ? AND symbol = ?", (ws_id, symbol)).fetchone()
                if exists:
                    conn.execute(
                        "UPDATE signal_state SET signal = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE workspace_id = ? AND symbol = ?",
                        (signal, ws_id, symbol))
                else:
                    conn.execute(
                        "INSERT INTO signal_state "
                        "(user_id, symbol, signal, workspace_id) VALUES (?, ?, ?, ?)",
                        (user_id, symbol, signal, ws_id))
                return True
            ws_id = self._default_write_workspace(conn, user_id)
            if ws_id is not None:
                exists = conn.execute(
                    "SELECT 1 FROM signal_state "
                    "WHERE user_id = ? AND symbol = ?", (user_id, symbol)).fetchone()
                if exists:
                    conn.execute(
                        "UPDATE signal_state SET signal = ?, workspace_id = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE user_id = ? AND symbol = ?",
                        (signal, ws_id, user_id, symbol))
                else:
                    conn.execute(
                        "INSERT INTO signal_state "
                        "(user_id, symbol, signal, workspace_id) VALUES (?, ?, ?, ?)",
                        (user_id, symbol, signal, ws_id))
            else:
                conn.execute(
                    "INSERT INTO signal_state (user_id, symbol, signal) VALUES (?, ?, ?) "
                    "ON CONFLICT(user_id, symbol) DO UPDATE SET signal = excluded.signal, "
                    "updated_at = CURRENT_TIMESTAMP", (user_id, symbol, signal))
        return True

    def watchlist_user_ids(self):
        with self._connect() as conn:
            return [r[0] for r in conn.execute(
                "SELECT DISTINCT user_id FROM watchlist")]

    # -- user settings -----------------------------------------------------------
    def settings(self, user_id):
        with self._connect() as conn:
            return {r["key"]: r["value"] for r in conn.execute(
                "SELECT key, value FROM user_settings WHERE user_id = ?",
                (user_id,))}

    def get_setting(self, user_id, key, default=None):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM user_settings WHERE user_id = ? AND key = ?",
                (user_id, key)).fetchone()
        return row[0] if row else default

    def set_setting(self, user_id, key, value):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value",
                (user_id, key, str(value)))

    # -- pending digest queue -----------------------------------------------------
    def add_pending(self, user_id, kind, title, body="", link=""):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO pending_digest (user_id, kind, title, body, link) "
                "VALUES (?, ?, ?, ?, ?)", (user_id, kind, title, body, link))

    def pending(self, user_id):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, kind, title, body, link, created_at FROM pending_digest "
                "WHERE user_id = ? ORDER BY id", (user_id,))]

    def pending_user_ids(self):
        with self._connect() as conn:
            return [r[0] for r in conn.execute(
                "SELECT DISTINCT user_id FROM pending_digest")]

    def clear_pending(self, user_id):
        with self._connect() as conn:
            conn.execute("DELETE FROM pending_digest WHERE user_id = ?", (user_id,))

    # -- prediction disk cache -----------------------------------------------------
    def get_cached_prediction(self, symbol, max_age_seconds=900):
        from datetime import datetime, timedelta

        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload, computed_at FROM prediction_cache WHERE symbol = ?",
                (symbol.upper(),)).fetchone()
        if row is None:
            return None
        try:
            stamp = datetime.fromisoformat(row["computed_at"])
        except ValueError:
            return None
        if datetime.now() - stamp > timedelta(seconds=max_age_seconds):
            return None
        return json.loads(row["payload"])

    def set_cached_prediction(self, symbol, payload):
        from datetime import datetime

        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO prediction_cache (symbol, payload, computed_at) "
                "VALUES (?, ?, ?)", (symbol.upper(), json.dumps(payload), now))

    def prediction_cache_count(self):
        with self._connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM prediction_cache").fetchone()[0]

    # -- audit log -------------------------------------------------------------
    def log_action(self, user_id, action, detail=""):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_log (user_id, action, detail) VALUES (?, ?, ?)",
                (user_id, action, detail))

    # -- read-replica routing (optional; default is the primary) --------------
    def _open_primary(self):
        return sqlite3.connect(self.path)

    def _open_replica(self, url):
        return sqlite3.connect(url)

    def configure_read_replica(self, url):
        """Route read-only queries to ``url`` with failover to the primary."""
        from backend.scale import ReadReplicaRouter
        self._read_router = ReadReplicaRouter(
            self._open_primary, [lambda: self._open_replica(url)])
        return self._read_router

    @contextmanager
    def read_connect(self):
        """Connection for read-only queries (replica when configured)."""
        router = getattr(self, "_read_router", None)
        if router is None:
            with self._connect() as conn:
                yield conn
            return
        conn = router.for_read()
        try:
            yield conn
        finally:
            conn.close()

    def audit_log(self, user_id, limit=100):
        with self.read_connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, action, detail, created_at FROM audit_log "
                "WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit))]

    # -- hash-chained append-only audit trail ----------------------------------
    def audit_append(self, user_id, actor, action, target="", before=None,
                     after=None, payload=None):
        """Append a tamper-evident entry chained over the previous hash.

        Serialised by a process lock; the chain is global (one row links to
        the previous entry regardless of user), while reads are user-scoped.
        """
        import hashlib
        entry = {
            "user_id": int(user_id or 0),
            "actor": str(actor or "user")[:120],
            "action": str(action or "")[:120],
            "target": str(target or "")[:200],
            "before_hash": _content_hash(before),
            "after_hash": _content_hash(after),
            "payload": json.dumps(payload or {}, sort_keys=True, default=str),
        }
        with _AUDIT_LOCK:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT entry_hash FROM audit_chain ORDER BY id DESC LIMIT 1"
                ).fetchone()
                prev = row[0] if row else "0" * 64
                body = "|".join([prev, str(entry["user_id"]), entry["actor"],
                                 entry["action"], entry["target"],
                                 entry["before_hash"], entry["after_hash"],
                                 entry["payload"]])
                entry_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
                cur = conn.execute(
                    "INSERT INTO audit_chain (user_id, actor, action, target, "
                    "before_hash, after_hash, payload, prev_hash, entry_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (entry["user_id"], entry["actor"], entry["action"],
                     entry["target"], entry["before_hash"], entry["after_hash"],
                     entry["payload"], prev, entry_hash))
                new_id = cur.lastrowid
        return {"id": new_id, "entry_hash": entry_hash, "prev_hash": prev}

    def audit_entries(self, user_id, action=None, before_id=None, limit=50):
        """User-scoped page of audit entries (newest first) + next cursor."""
        limit = max(1, min(200, int(limit)))
        sql = ("SELECT id, actor, action, target, before_hash, after_hash, "
               "payload, prev_hash, entry_hash, created_at FROM audit_chain "
               "WHERE user_id = ?")
        params = [int(user_id or 0)]
        if action:
            sql += " AND action = ?"
            params.append(str(action))
        if before_id:
            sql += " AND id < ?"
            params.append(int(before_id))
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit + 1)
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(sql, params)]
        for r in rows:
            try:
                r["payload"] = json.loads(r["payload"])
            except (TypeError, ValueError):
                pass
        return {"entries": rows[:limit],
                "next_before_id": rows[limit - 1]["id"] if len(rows) > limit else None}

    def verify_audit_chain(self):
        """Verify the whole chain. Returns (ok, first_bad_id_or_None)."""
        import hashlib
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, user_id, actor, action, target, before_hash, "
                "after_hash, payload, prev_hash, entry_hash FROM audit_chain "
                "ORDER BY id ASC").fetchall()
        expected_prev = "0" * 64
        for row in rows:
            if row["prev_hash"] != expected_prev:
                return False, row["id"]
            body = "|".join([row["prev_hash"], str(row["user_id"]), row["actor"],
                             row["action"], row["target"], row["before_hash"],
                             row["after_hash"], row["payload"]])
            if hashlib.sha256(body.encode("utf-8")).hexdigest() != row["entry_hash"]:
                return False, row["id"]
            expected_prev = row["entry_hash"]
        return True, None
    # -- outbound webhook deliveries -------------------------------------------
    _WEBHOOK_FIELDS = {"status", "attempts", "max_attempts", "next_attempt_at",
                       "last_status", "last_error", "updated_at", "delivered_at"}

    def _webhook_row(self, row):
        out = dict(row)
        try:
            out["envelope"] = json.loads(out.pop("envelope_json"))
        except (TypeError, ValueError):
            out["envelope"] = {}
        try:
            out["payload"] = json.loads(out.pop("payload_json"))
        except (TypeError, ValueError):
            out["payload"] = {}
        return out

    def create_webhook_delivery(self, user_id, event_id, event_type, url,
                                envelope, payload, max_attempts=5):
        from datetime import datetime
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO webhook_deliveries (user_id, event_id, event_type, url, "
                "envelope_json, payload_json, status, attempts, max_attempts, "
                "next_attempt_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?)",
                (int(user_id or 0), str(event_id), str(event_type), str(url),
                 json.dumps(envelope), json.dumps(payload), int(max_attempts),
                 now, now, now))
            delivery_id = cur.lastrowid
        return self.webhook_delivery(delivery_id)

    def webhook_delivery(self, delivery_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM webhook_deliveries WHERE id = ?",
                (int(delivery_id),)).fetchone()
        return self._webhook_row(row) if row else None

    def update_webhook_delivery(self, delivery_id, **fields):
        allowed = {k: v for k, v in fields.items()
                   if k in self._WEBHOOK_FIELDS}
        if not allowed:
            return False
        cols = ", ".join(f"{k} = ?" for k in allowed)  # whitelisted names only
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE webhook_deliveries SET {cols} WHERE id = ?",
                (*allowed.values(), int(delivery_id)))
            return cur.rowcount > 0

    def due_webhook_deliveries(self, now_iso, limit=100):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM webhook_deliveries WHERE status = 'pending' "
                "AND (next_attempt_at IS NULL OR next_attempt_at <= ?) "
                "ORDER BY next_attempt_at, id LIMIT ?",
                (str(now_iso), int(limit))).fetchall()
        return [self._webhook_row(r) for r in rows]

    def reset_webhook_delivery(self, delivery_id, next_attempt_at=None):
        from datetime import datetime
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE webhook_deliveries SET status = 'pending', attempts = 0, "
                "next_attempt_at = ?, last_error = '', updated_at = ? WHERE id = ?",
                (next_attempt_at or now, now, int(delivery_id)))
            return cur.rowcount > 0

    def list_webhook_deliveries(self, user_id, limit=50):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM webhook_deliveries WHERE user_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (int(user_id or 0), int(limit))).fetchall()
        return [self._webhook_row(r) for r in rows]

    # -- alert templates ---------------------------------------------------------
    def templates(self, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                return [dict(r) for r in conn.execute(
                    "SELECT id, name, condition, trailing_pct, note, created_at "
                    "FROM alert_templates WHERE workspace_id = ? ORDER BY name",
                    (ws_id,))]
            return [dict(r) for r in conn.execute(
                "SELECT id, name, condition, trailing_pct, note, created_at "
                "FROM alert_templates WHERE user_id = ? ORDER BY name", (user_id,))]

    def template(self, tpl_id, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT id, name, condition, trailing_pct, note, created_at "
                    "FROM alert_templates WHERE id = ? AND workspace_id = ?",
                    (tpl_id, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, name, condition, trailing_pct, note, created_at "
                    "FROM alert_templates WHERE id = ? AND user_id = ?",
                    (tpl_id, user_id)).fetchone()
        return dict(row) if row else None

    def save_template(self, user_id, name, condition, trailing_pct=None, note="",
                      workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
                existing = conn.execute(
                    "SELECT id FROM alert_templates "
                    "WHERE workspace_id = ? AND name = ?", (ws_id, name)).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE alert_templates SET condition = ?, trailing_pct = ?, "
                        "note = ? WHERE id = ?",
                        (condition, trailing_pct, note, existing[0]))
                else:
                    conn.execute(
                        "INSERT INTO alert_templates "
                        "(user_id, name, condition, trailing_pct, note, workspace_id) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (user_id, name, condition, trailing_pct, note, ws_id))
            else:
                ws_id = self._default_write_workspace(conn, user_id)
                if ws_id is not None:
                    existing = conn.execute(
                        "SELECT id FROM alert_templates "
                        "WHERE workspace_id = ? AND name = ?",
                        (ws_id, name)).fetchone()
                    if existing:
                        conn.execute(
                            "UPDATE alert_templates SET condition = ?, trailing_pct = ?, "
                            "note = ? WHERE id = ?",
                            (condition, trailing_pct, note, existing[0]))
                    else:
                        conn.execute(
                            "INSERT INTO alert_templates "
                            "(user_id, name, condition, trailing_pct, note, workspace_id) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (user_id, name, condition, trailing_pct, note, ws_id))
                else:
                    conn.execute(
                        "INSERT INTO alert_templates "
                        "(user_id, name, condition, trailing_pct, note) "
                        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, name) "
                        "DO UPDATE SET condition = excluded.condition, "
                        "trailing_pct = excluded.trailing_pct, note = excluded.note",
                        (user_id, name, condition, trailing_pct, note))
        rows = self.templates(user_id, workspace_id=workspace_id)
        return next((t for t in rows if t["name"] == name), None)

    def delete_template(self, tpl_id, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM alert_templates "
                    "WHERE id = ? AND workspace_id = ?", (tpl_id, ws_id))
                return True
            conn.execute(
                "DELETE FROM alert_templates WHERE id = ? AND user_id = ?",
                (tpl_id, user_id))
        return True

    # -- analyst-target crossing state ------------------------------------------
    def target_state(self, user_id, symbol, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT above_target FROM analyst_target_state "
                    "WHERE workspace_id = ? AND symbol = ?",
                    (ws_id, symbol)).fetchone()
            else:
                row = conn.execute(
                    "SELECT above_target FROM analyst_target_state "
                    "WHERE user_id = ? AND symbol = ?", (user_id, symbol)).fetchone()
        return (bool(row[0]) if row else None)

    def set_target_state(self, user_id, symbol, above, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                ws_row = conn.execute(
                    "SELECT 1 FROM analyst_target_state "
                    "WHERE workspace_id = ? AND symbol = ?",
                    (ws_id, symbol)).fetchone()
                if ws_row:
                    conn.execute(
                        "UPDATE analyst_target_state SET above_target = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE workspace_id = ? AND symbol = ?",
                        (1 if above else 0, ws_id, symbol))
                else:
                    conn.execute(
                        "INSERT INTO analyst_target_state "
                        "(user_id, symbol, above_target, workspace_id) "
                        "VALUES (?, ?, ?, ?)",
                        (user_id, symbol, 1 if above else 0, ws_id))
                return True
            ws_id = self._default_write_workspace(conn, user_id)
            if ws_id is not None:
                exists = conn.execute(
                    "SELECT 1 FROM analyst_target_state "
                    "WHERE user_id = ? AND symbol = ?",
                    (user_id, symbol)).fetchone()
                if exists:
                    conn.execute(
                        "UPDATE analyst_target_state SET above_target = ?, "
                        "workspace_id = ?, updated_at = CURRENT_TIMESTAMP "
                        "WHERE user_id = ? AND symbol = ?",
                        (1 if above else 0, ws_id, user_id, symbol))
                else:
                    conn.execute(
                        "INSERT INTO analyst_target_state "
                        "(user_id, symbol, above_target, workspace_id) "
                        "VALUES (?, ?, ?, ?)",
                        (user_id, symbol, 1 if above else 0, ws_id))
            else:
                conn.execute(
                    "INSERT INTO analyst_target_state (user_id, symbol, above_target) "
                    "VALUES (?, ?, ?) ON CONFLICT(user_id, symbol) DO UPDATE SET "
                    "above_target = excluded.above_target, "
                    "updated_at = CURRENT_TIMESTAMP",
                    (user_id, symbol, 1 if above else 0))
        return True

    # -- prediction-shift state ---------------------------------------------------
    def pred_state(self, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return {}
                return {r["symbol"]: r["change_pct"] for r in conn.execute(
                    "SELECT symbol, change_pct FROM prediction_state "
                    "WHERE workspace_id = ?", (ws_id,))}
            return {r["symbol"]: r["change_pct"] for r in conn.execute(
                "SELECT symbol, change_pct FROM prediction_state WHERE user_id = ?",
                (user_id,))}

    def set_pred_state(self, user_id, symbol, change_pct, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                exists = conn.execute(
                    "SELECT 1 FROM prediction_state "
                    "WHERE workspace_id = ? AND symbol = ?", (ws_id, symbol)).fetchone()
                if exists:
                    conn.execute(
                        "UPDATE prediction_state SET change_pct = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE workspace_id = ? AND symbol = ?",
                        (change_pct, ws_id, symbol))
                else:
                    conn.execute(
                        "INSERT INTO prediction_state "
                        "(user_id, symbol, change_pct, workspace_id) "
                        "VALUES (?, ?, ?, ?)",
                        (user_id, symbol, change_pct, ws_id))
                return True
            ws_id = self._default_write_workspace(conn, user_id)
            if ws_id is not None:
                exists = conn.execute(
                    "SELECT 1 FROM prediction_state "
                    "WHERE user_id = ? AND symbol = ?", (user_id, symbol)).fetchone()
                if exists:
                    conn.execute(
                        "UPDATE prediction_state SET change_pct = ?, "
                        "workspace_id = ?, updated_at = CURRENT_TIMESTAMP "
                        "WHERE user_id = ? AND symbol = ?",
                        (change_pct, ws_id, user_id, symbol))
                else:
                    conn.execute(
                        "INSERT INTO prediction_state "
                        "(user_id, symbol, change_pct, workspace_id) "
                        "VALUES (?, ?, ?, ?)",
                        (user_id, symbol, change_pct, ws_id))
            else:
                conn.execute(
                    "INSERT INTO prediction_state (user_id, symbol, change_pct) "
                    "VALUES (?, ?, ?) ON CONFLICT(user_id, symbol) DO UPDATE SET "
                    "change_pct = excluded.change_pct, "
                    "updated_at = CURRENT_TIMESTAMP",
                    (user_id, symbol, change_pct))
        return True

    # -- fundamental-value alerts ---------------------------------------------------
    def fund_alerts(self, user_id, active_only=False, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                sql = ("SELECT id, symbol, metric, threshold, direction, active, "
                       "last_value, triggered_at, created_at FROM fundamental_alerts "
                       "WHERE workspace_id = ?")
                params = (ws_id,)
            else:
                sql = ("SELECT id, symbol, metric, threshold, direction, active, "
                       "last_value, triggered_at, created_at FROM fundamental_alerts "
                       "WHERE user_id = ?")
                params = (user_id,)
            if active_only:
                sql += " AND active = 1"
            sql += " ORDER BY id DESC"
            rows = [dict(r) for r in conn.execute(sql, params)]
        for r in rows:
            r["active"] = bool(r["active"])
        return rows

    def all_active_fund_alerts(self):
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, user_id, symbol, metric, threshold, direction, "
                "last_value FROM fundamental_alerts WHERE active = 1 ORDER BY id")]
        return rows

    def fund_alert(self, fid, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT id, user_id, symbol, metric, threshold, direction, active, "
                    "last_value, triggered_at, created_at, workspace_id "
                    "FROM fundamental_alerts WHERE id = ? AND workspace_id = ?",
                    (fid, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, user_id, symbol, metric, threshold, direction, active, "
                    "last_value, triggered_at, created_at, workspace_id "
                    "FROM fundamental_alerts WHERE id = ?", (fid,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["active"] = bool(out["active"])
        return out

    def create_fund_alert(self, user_id, symbol, metric, threshold, direction,
                          last_value=None, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO fundamental_alerts "
                "(user_id, symbol, metric, threshold, direction, last_value, "
                "workspace_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, symbol, metric, threshold, direction, last_value, ws_id))
            fid = cur.lastrowid
        return self.fund_alert(fid)

    def fund_alert_update(self, fid, last_value, triggered=False,
                          workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                scope_sql, scope_val = " AND workspace_id = ?", (ws_id,)
            else:
                scope_sql, scope_val = "", ()
            if triggered:
                conn.execute(
                    "UPDATE fundamental_alerts SET last_value = ?, active = 0, "
                    "triggered_at = CURRENT_TIMESTAMP WHERE id = ?" + scope_sql,
                    (last_value, fid, *scope_val))
            else:
                conn.execute(
                    "UPDATE fundamental_alerts SET last_value = ? "
                    "WHERE id = ?" + scope_sql,
                    (last_value, fid, *scope_val))
        return True

    def delete_fund_alert(self, fid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM fundamental_alerts "
                    "WHERE id = ? AND workspace_id = ?", (fid, ws_id))
                return True
            conn.execute(
                "DELETE FROM fundamental_alerts WHERE id = ? AND user_id = ?",
                (fid, user_id))
        return True

    # -- formula alerts -------------------------------------------------------
    def formula_alerts(self, user_id, active_only=False, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                sql = ("SELECT id, symbol, formula, active, last_value, triggered_at, "
                       "created_at FROM formula_alerts WHERE workspace_id = ?")
                params = (ws_id,)
            else:
                sql = ("SELECT id, symbol, formula, active, last_value, triggered_at, "
                       "created_at FROM formula_alerts WHERE user_id = ?")
                params = (user_id,)
            if active_only:
                sql += " AND active = 1"
            sql += " ORDER BY id DESC"
            rows = [dict(r) for r in conn.execute(sql, params)]
        for r in rows:
            r["active"] = bool(r["active"])
        return rows

    def all_active_formula_alerts(self):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, user_id, symbol, formula, last_value "
                "FROM formula_alerts WHERE active = 1 ORDER BY id")]

    def formula_alert(self, fid, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT id, user_id, symbol, formula, active, last_value, "
                    "triggered_at, created_at, workspace_id FROM formula_alerts "
                    "WHERE id = ? AND workspace_id = ?", (fid, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, user_id, symbol, formula, active, last_value, "
                    "triggered_at, created_at, workspace_id FROM formula_alerts "
                    "WHERE id = ?", (fid,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["active"] = bool(out["active"])
        return out

    def create_formula_alert(self, user_id, symbol, formula, last_value=None,
                             workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO formula_alerts "
                "(user_id, symbol, formula, last_value, workspace_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, symbol, formula, last_value, ws_id))
            fid = cur.lastrowid
        return self.formula_alert(fid)

    def formula_alert_update(self, fid, last_value, triggered=False,
                             workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                scope_sql, scope_val = " AND workspace_id = ?", (ws_id,)
            else:
                scope_sql, scope_val = "", ()
            if triggered:
                conn.execute(
                    "UPDATE formula_alerts SET last_value = ?, active = 0, "
                    "triggered_at = CURRENT_TIMESTAMP WHERE id = ?" + scope_sql,
                    (last_value, fid, *scope_val))
            else:
                conn.execute(
                    "UPDATE formula_alerts SET last_value = ? WHERE id = ?" + scope_sql,
                    (last_value, fid, *scope_val))
        return True

    def delete_formula_alert(self, fid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM formula_alerts "
                    "WHERE id = ? AND workspace_id = ?", (fid, ws_id))
                return True
            conn.execute(
                "DELETE FROM formula_alerts WHERE id = ? AND user_id = ?",
                (fid, user_id))
        return True

    # -- strategy alerts (custom-DSL signal alerts) -----------------------------
    def strategy_alerts(self, user_id, active_only=False, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                sql = ("SELECT id, symbol, entry_expr, exit_expr, active, last_signal, "
                       "last_trade_date, triggered_at, created_at FROM strategy_alerts "
                       "WHERE workspace_id = ?")
                params = (ws_id,)
            else:
                sql = ("SELECT id, symbol, entry_expr, exit_expr, active, last_signal, "
                       "last_trade_date, triggered_at, created_at FROM strategy_alerts "
                       "WHERE user_id = ?")
                params = (user_id,)
            if active_only:
                sql += " AND active = 1"
            sql += " ORDER BY id DESC"
            rows = [dict(r) for r in conn.execute(sql, params)]
        for r in rows:
            r["active"] = bool(r["active"])
        return rows

    def all_active_strategy_alerts(self):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, user_id, symbol, entry_expr, exit_expr, last_signal, "
                "last_trade_date FROM strategy_alerts WHERE active = 1 ORDER BY id")]

    def strategy_alert(self, sid, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT id, user_id, symbol, entry_expr, exit_expr, active, "
                    "last_signal, last_trade_date, triggered_at, created_at, "
                    "workspace_id FROM strategy_alerts "
                    "WHERE id = ? AND workspace_id = ?", (sid, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, user_id, symbol, entry_expr, exit_expr, active, "
                    "last_signal, last_trade_date, triggered_at, created_at, "
                    "workspace_id FROM strategy_alerts WHERE id = ?", (sid,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["active"] = bool(out["active"])
        return out

    def create_strategy_alert(self, user_id, symbol, entry_expr, exit_expr="",
                              last_signal=None, last_trade_date=None,
                              workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO strategy_alerts "
                "(user_id, symbol, entry_expr, exit_expr, last_signal, "
                "last_trade_date, workspace_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, symbol, entry_expr, exit_expr or "",
                 last_signal, last_trade_date, ws_id))
            sid = cur.lastrowid
        return self.strategy_alert(sid)

    def strategy_alert_update(self, sid, last_signal=None, last_trade_date=None,
                              triggered=False, workspace_id=None, user_id=None):
        sets, vals = [], []
        if last_signal is not None:
            sets.append("last_signal = ?"); vals.append(last_signal)
        if last_trade_date is not None:
            sets.append("last_trade_date = ?"); vals.append(last_trade_date)
        if triggered:
            sets.append("triggered_at = CURRENT_TIMESTAMP")
        if not sets:
            return False
        with self._connect() as conn:
            scope_sql = ""
            where_vals = [sid]
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                scope_sql = " AND workspace_id = ?"
                where_vals.append(ws_id)
            conn.execute(
                f"UPDATE strategy_alerts SET {', '.join(sets)} "
                f"WHERE id = ?{scope_sql}", vals + where_vals)
        return True

    def delete_strategy_alert(self, sid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM strategy_alerts "
                    "WHERE id = ? AND workspace_id = ?", (sid, ws_id))
                return True
            conn.execute(
                "DELETE FROM strategy_alerts WHERE id = ? AND user_id = ?",
                (sid, user_id))
        return True

    # -- OI-change alerts ---------------------------------------------------------
    def oi_alerts(self, user_id, active_only=False, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                sql = ("SELECT id, symbol, strike, kind, threshold_pct, direction, "
                       "active, last_batch, triggered_at, created_at FROM oi_alerts "
                       "WHERE workspace_id = ?")
                params = (ws_id,)
            else:
                sql = ("SELECT id, symbol, strike, kind, threshold_pct, direction, "
                       "active, last_batch, triggered_at, created_at FROM oi_alerts "
                       "WHERE user_id = ?")
                params = (user_id,)
            if active_only:
                sql += " AND active = 1"
            sql += " ORDER BY id DESC"
            rows = [dict(r) for r in conn.execute(sql, params)]
        for r in rows:
            r["active"] = bool(r["active"])
        return rows

    def oi_alert_user_ids(self):
        with self._connect() as conn:
            return [r[0] for r in conn.execute(
                "SELECT DISTINCT user_id FROM oi_alerts WHERE active = 1")]

    def oi_alert(self, oid, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT id, user_id, symbol, strike, kind, threshold_pct, "
                    "direction, active, last_batch, triggered_at, created_at, "
                    "workspace_id FROM oi_alerts "
                    "WHERE id = ? AND workspace_id = ?", (oid, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, user_id, symbol, strike, kind, threshold_pct, "
                    "direction, active, last_batch, triggered_at, created_at, "
                    "workspace_id FROM oi_alerts WHERE id = ?", (oid,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["active"] = bool(out["active"])
        return out

    def create_oi_alert(self, user_id, symbol, strike, kind, threshold_pct,
                        direction, last_batch=None, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO oi_alerts "
                "(user_id, symbol, strike, kind, threshold_pct, direction, "
                "last_batch, workspace_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, symbol, strike, kind, threshold_pct, direction,
                 last_batch, ws_id))
            oid = cur.lastrowid
        return self.oi_alert(oid)

    def oi_alert_update(self, oid, last_batch=None, triggered=False,
                        workspace_id=None, user_id=None):
        sets, vals = [], []
        if last_batch is not None:
            sets.append("last_batch = ?"); vals.append(last_batch)
        if triggered:
            sets.append("triggered_at = CURRENT_TIMESTAMP")
        if not sets:
            return False
        with self._connect() as conn:
            scope_sql = ""
            where_vals = [oid]
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                scope_sql = " AND workspace_id = ?"
                where_vals.append(ws_id)
            conn.execute(
                f"UPDATE oi_alerts SET {', '.join(sets)} WHERE id = ?{scope_sql}",
                vals + where_vals)
        return True

    def delete_oi_alert(self, oid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM oi_alerts WHERE id = ? AND workspace_id = ?",
                    (oid, ws_id))
                return True
            conn.execute("DELETE FROM oi_alerts WHERE id = ? AND user_id = ?",
                         (oid, user_id))
        return True

    # -- BYOK broker credentials (encrypted secrets) -----------------------------
    def save_broker_cred(self, user_id, provider, api_key_enc, token_enc,
                         client_id=None, extra=None):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO broker_credentials "
                "(user_id, provider, api_key_enc, access_token_enc, client_id, "
                "extra_json, updated_at) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (user_id, provider, api_key_enc, token_enc, client_id or "",
                 json.dumps(extra or {})))
        return self.broker_cred(user_id, provider)

    def broker_cred(self, user_id, provider):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT user_id, provider, api_key_enc, access_token_enc, "
                "client_id, extra_json, updated_at FROM broker_credentials "
                "WHERE user_id = ? AND provider = ?",
                (user_id, provider)).fetchone()
        if row is None:
            return None
        out = dict(row)
        try:
            out["extra"] = json.loads(out.pop("extra_json") or "{}")
        except (TypeError, ValueError):
            out["extra"] = {}
        return out

    def broker_creds(self, user_id):
        with self._connect() as conn:
            providers = [r[0] for r in conn.execute(
                "SELECT provider FROM broker_credentials WHERE user_id = ? "
                "ORDER BY provider", (user_id,))]
        return [self.broker_cred(user_id, p) for p in providers]

    def delete_broker_cred(self, user_id, provider):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM broker_credentials WHERE user_id = ? AND provider = ?",
                (user_id, provider))

    # -- background jobs ---------------------------------------------------------
    def create_job(self, user_id, kind, payload):
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO jobs (user_id, kind, payload_json) VALUES (?, ?, ?)",
                (user_id, kind, json.dumps(payload or {})))
            jid = cur.lastrowid
        return self.job(jid)

    def job(self, jid):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, user_id, kind, payload_json, status, progress_done, "
                "progress_total, result_json, error, created_at, updated_at "
                "FROM jobs WHERE id = ?", (jid,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        for key, json_key in (("payload_json", "payload"),
                              ("result_json", "result")):
            raw = out.pop(key)
            try:
                out[json_key] = json.loads(raw) if raw else None
            except (TypeError, ValueError):
                out[json_key] = None
        return out

    def jobs(self, user_id, limit=20):
        with self._connect() as conn:
            ids = [r[0] for r in conn.execute(
                "SELECT id FROM jobs WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, int(limit)))]
        return [self.job(i) for i in ids]

    def update_job(self, jid, status=None, progress_done=None,
                   progress_total=None, result=None, error=None):
        sets, vals = ["updated_at = CURRENT_TIMESTAMP"], []
        if status is not None:
            sets.append("status = ?"); vals.append(status)
        if progress_done is not None:
            sets.append("progress_done = ?"); vals.append(int(progress_done))
        if progress_total is not None:
            sets.append("progress_total = ?"); vals.append(int(progress_total))
        if result is not None:
            sets.append("result_json = ?"); vals.append(json.dumps(result))
        if error is not None:
            sets.append("error = ?"); vals.append(str(error)[:500])
        vals.append(jid)
        with self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", vals)

    # -- saved chart layouts -----------------------------------------------------
    def save_layout(self, user_id, name, params, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO saved_layouts (user_id, name, params_json, workspace_id) "
                "VALUES (?, ?, ?, ?)",
                (user_id, name, json.dumps(params or {}), ws_id))
            lid = cur.lastrowid
        return self.layout(lid)

    def layout(self, lid, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT id, user_id, name, params_json, created_at, workspace_id "
                    "FROM saved_layouts WHERE id = ? AND workspace_id = ?",
                    (lid, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, user_id, name, params_json, created_at, workspace_id "
                    "FROM saved_layouts WHERE id = ?", (lid,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        try:
            out["params"] = json.loads(out.pop("params_json") or "{}")
        except (TypeError, ValueError):
            out["params"] = {}
        return out

    def layouts(self, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM saved_layouts WHERE workspace_id = ? "
                    "ORDER BY id DESC", (ws_id,))]
            else:
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM saved_layouts WHERE user_id = ? ORDER BY id DESC",
                    (user_id,))]
        return [self.layout(i) for i in ids]

    def delete_layout(self, lid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM saved_layouts WHERE id = ? AND workspace_id = ?",
                    (lid, ws_id))
                return True
            conn.execute(
                "DELETE FROM saved_layouts WHERE id = ? AND user_id = ?",
                (lid, user_id))
        return True

    # -- saved backtests ---------------------------------------------------------
    def save_backtest(self, user_id, symbol, fast, slow, fee, result,
                      strategy="sma", workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO saved_backtests (user_id, symbol, fast, slow, fee, "
                "final_value, total_return_pct, buyhold_return_pct, "
                "max_drawdown_pct, n_trades, strategy, closed_trades, "
                "win_rate_pct, avg_win_pct, avg_loss_pct, sharpe_ratio, "
                "sortino_ratio, cagr_pct, exposure_pct, max_dd_duration_bars, "
                "workspace_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, symbol, fast, slow, fee, result.get("final_value"),
                 result.get("total_return_pct"), result.get("buyhold_return_pct"),
                 result.get("max_drawdown_pct"), result.get("n_trades"), strategy,
                 result.get("closed_trades"), result.get("win_rate_pct"),
                 result.get("avg_win_pct"), result.get("avg_loss_pct"),
                 result.get("sharpe_ratio"), result.get("sortino_ratio"),
                 result.get("cagr_pct"), result.get("exposure_pct"),
                 result.get("max_dd_duration_bars"), ws_id))
            bid = cur.lastrowid
        return self.backtest(bid, user_id)

    def backtest(self, bid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT * FROM saved_backtests "
                    "WHERE id = ? AND workspace_id = ?", (bid, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM saved_backtests WHERE id = ? AND user_id = ?",
                    (bid, user_id)).fetchone()
        return dict(row) if row else None

    def backtests(self, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                return [dict(r) for r in conn.execute(
                    "SELECT * FROM saved_backtests WHERE workspace_id = ? "
                    "ORDER BY id DESC", (ws_id,))]
            return [dict(r) for r in conn.execute(
                "SELECT * FROM saved_backtests WHERE user_id = ? ORDER BY id DESC",
                (user_id,))]

    def delete_backtest(self, bid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM saved_backtests WHERE id = ? AND workspace_id = ?",
                    (bid, ws_id))
                return True
            conn.execute(
                "DELETE FROM saved_backtests WHERE id = ? AND user_id = ?",
                (bid, user_id))
        return True

    def prune_logs(self, prediction_days=400, audit_days=365):
        """Delete aged live prediction rows and audit rows (backfill rows
        are the permanent track record and are always kept)."""
        from datetime import date as _date
        from datetime import datetime as _dt
        from datetime import timedelta as _td

        pred_cutoff = (_date.today() - _td(days=prediction_days)).isoformat()
        audit_cutoff = (_dt.now() - _td(days=audit_days)).strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM prediction_log WHERE source = 'live' "
                "AND as_of_date < ?", (pred_cutoff,))
            pred_deleted = cur.rowcount
            cur = conn.execute(
                "DELETE FROM audit_log WHERE created_at < ?", (audit_cutoff,))
            audit_deleted = cur.rowcount
        return {"predictions_pruned": pred_deleted, "audit_pruned": audit_deleted}

    # -- paper trades ---------------------------------------------------------------
    def paper_trade_add(self, user_id, symbol, side, qty, price, source="manual",
                        note="", workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return None
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            cur = conn.execute(
                "INSERT INTO paper_trades (user_id, symbol, side, qty, price, "
                "source, note, workspace_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, symbol.upper(), side, float(qty), float(price), source,
                 note or "", ws_id))
            tid = cur.lastrowid
        return self.paper_trade(tid, user_id)

    def paper_trade(self, tid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return None
                row = conn.execute(
                    "SELECT * FROM paper_trades "
                    "WHERE id = ? AND workspace_id = ?", (tid, ws_id)).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM paper_trades WHERE id = ? AND user_id = ?",
                    (tid, user_id)).fetchone()
        return dict(row) if row else None

    def paper_trades(self, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                return [dict(r) for r in conn.execute(
                    "SELECT * FROM paper_trades WHERE workspace_id = ? ORDER BY id",
                    (ws_id,))]
            return [dict(r) for r in conn.execute(
                "SELECT * FROM paper_trades WHERE user_id = ? ORDER BY id",
                (user_id,))]

    def paper_trade_delete(self, tid, user_id, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "DELETE FROM paper_trades WHERE id = ? AND workspace_id = ?",
                    (tid, ws_id))
                return True
            conn.execute(
                "DELETE FROM paper_trades WHERE id = ? AND user_id = ?",
                (tid, user_id))
        return True

    # -- push subscriptions -------------------------------------------------------
    def save_subscription(self, user_id, endpoint, p256dh, auth):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(endpoint) DO UPDATE SET "
                "user_id = excluded.user_id, p256dh = excluded.p256dh, "
                "auth = excluded.auth",
                (user_id, endpoint, p256dh, auth))
        return self.subscriptions(user_id)

    def subscriptions(self, user_id):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, endpoint, p256dh, auth, created_at "
                "FROM push_subscriptions WHERE user_id = ? ORDER BY id", (user_id,))]

    def delete_subscription(self, user_id, endpoint):
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM push_subscriptions WHERE user_id = ? AND endpoint = ?",
                (user_id, endpoint))

    def alert_reactivate(self, alert_id, workspace_id=None, user_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "edit_data")
                if not allowed:
                    return False
                conn.execute(
                    "UPDATE alerts SET active = 1, triggered_at = NULL, "
                    "triggered_price = NULL WHERE id = ? AND workspace_id = ?",
                    (alert_id, ws_id))
                return True
            conn.execute(
                "UPDATE alerts SET active = 1, triggered_at = NULL, "
                "triggered_price = NULL WHERE id = ?", (alert_id,))
        return True

    def create_share_link(self, token_id, user_id, kind, payload, expires_at,
                          workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "create_share")
                if not allowed:
                    return False
            else:
                ws_id = self._default_write_workspace(conn, user_id)
            conn.execute(
                "INSERT INTO share_links "
                "(token_id, user_id, kind, payload_json, expires_at, workspace_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (token_id, int(user_id or 0), str(kind or "snapshot"),
                 json.dumps(payload), str(expires_at), ws_id),
            )
        return True

    def get_share_link(self, token_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT token_id, kind, payload_json, expires_at, revoked, "
                "created_at, workspace_id "
                "FROM share_links WHERE token_id = ?", (token_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "token_id": row[0],
            "kind": row[1],
            "payload": json.loads(row[2]),
            "expires_at": row[3],
            "revoked": bool(row[4]),
            "created_at": row[5],
            "workspace_id": row[6],
        }

    def list_share_links(self, user_id, limit=50, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "read")
                if not allowed:
                    return []
                rows = conn.execute(
                    "SELECT token_id, kind, expires_at, revoked, created_at "
                    "FROM share_links WHERE workspace_id = ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (ws_id, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT token_id, kind, expires_at, revoked, created_at "
                    "FROM share_links WHERE user_id = ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (int(user_id or 0), int(limit)),
                ).fetchall()
        return [{"token_id": r[0], "kind": r[1], "expires_at": r[2],
                 "revoked": bool(r[3]), "created_at": r[4]} for r in rows]

    def revoke_share_link(self, token_id, user_id=None, workspace_id=None):
        with self._connect() as conn:
            if workspace_id is not None:
                allowed, ws_id = self._check_workspace(
                    conn, workspace_id, user_id, "create_share")
                if not allowed:
                    return False
                cur = conn.execute(
                    "UPDATE share_links SET revoked = 1 "
                    "WHERE token_id = ? AND workspace_id = ?",
                    (token_id, ws_id),
                )
                return cur.rowcount > 0
            if user_id is not None:
                cur = conn.execute(
                    "UPDATE share_links SET revoked = 1 WHERE token_id = ? AND user_id = ?",
                    (token_id, int(user_id)),
                )
            else:
                cur = conn.execute(
                    "UPDATE share_links SET revoked = 1 WHERE token_id = ?",
                    (token_id,),
                )
            return cur.rowcount > 0

_POSTGRES_PREFIXES = ("postgres://", "postgresql://")


def is_postgres_url(url):
    return str(url or "").strip().startswith(_POSTGRES_PREFIXES)


def schema_statements(schema=SCHEMA):
    """Ordered individual DDL statements (used by the migration runner)."""
    return [s.strip() for s in str(schema).split(";") if s.strip()]


def _rewrite_insert_variants(sql):
    import re
    m = re.match(r"\s*INSERT\s+OR\s+REPLACE\s+INTO\s+(\w+)\s*\(([^)]+)\)", sql, re.I)
    if m:
        table, cols = m.group(1), [c.strip() for c in m.group(2).split(",")]
        head = f"INSERT INTO {table} ({', '.join(cols)})"
        rest = sql[m.end():]
        updates = ", ".join(f"{c} = excluded.{c}" for c in cols[1:])
        conflict_cols = {
            "settings": ("user_id", "key"),
            "user_settings": ("user_id", "key"),
            "prediction_cache": ("symbol",),
            "broker_credentials": ("user_id", "provider"),
        }.get(table.lower())
        target = (f"({', '.join(conflict_cols)})" if conflict_cols else "")
        conflict = (f" ON CONFLICT {target} DO UPDATE SET {updates}" if updates
                    else " ON CONFLICT DO NOTHING")
        return head + rest + conflict
    m = re.match(r"\s*INSERT\s+OR\s+IGNORE\s+INTO\s+(\w+)\s*\(([^)]+)\)", sql, re.I)
    if m:
        table, cols = m.group(1), [c.strip() for c in m.group(2).split(",")]
        return (f"INSERT INTO {table} ({', '.join(cols)})" + sql[m.end():]
                + " ON CONFLICT DO NOTHING")
    return sql


def adapt_sql_for_postgres(sql):
    """Translate SQLite SQL and qmark placeholders for Postgres/psycopg."""
    out = _rewrite_insert_variants(str(sql))
    out = out.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    out = out.replace("AUTOINCREMENT", "")
    out = out.replace("?", "%s")
    return out


class _PgRow(dict):
    """sqlite3.Row-like access: supports row[0] and row["name"]."""

    def __init__(self, columns, values):
        super().__init__(zip(columns, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        return self._values[key] if isinstance(key, int) else dict.__getitem__(self, key)


class _PgCursor:
    def __init__(self, cur, conn=None):
        self._cur = cur
        self._conn = conn
        self._columns = [c[0] for c in (getattr(cur, "description", None) or [])]

    def _wrap(self, row):
        return None if row is None else _PgRow(self._columns, row)

    def fetchone(self):
        return self._wrap(self._cur.fetchone())

    def fetchall(self):
        return [self._wrap(r) for r in self._cur.fetchall()]

    def __iter__(self):
        return (self._wrap(r) for r in self._cur)

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def lastrowid(self):
        # psycopg has no lastrowid. Read the sequence value created by the
        # preceding INSERT on this connection for Store methods that expect it.
        value = getattr(self._cur, "lastrowid", None)
        if value is not None or self._conn is None:
            return value
        try:
            probe = self._conn.cursor()
            probe.execute("SELECT lastval()")
            row = probe.fetchone()
            probe.close()
            return row[0] if row else None
        except Exception:
            return None


class _PgConnection:
    """sqlite3.Connection-compatible facade over a psycopg connection."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        cur = self._conn.cursor()
        cur.execute(adapt_sql_for_postgres(sql), params or ())
        return _PgCursor(cur, self._conn)

    def executemany(self, sql, seq):
        cur = self._conn.cursor()
        cur.executemany(adapt_sql_for_postgres(sql), seq)
        return _PgCursor(cur, self._conn)

    def executescript(self, script):
        cur = self._conn.cursor()
        for stmt in schema_statements(script):
            cur.execute(adapt_sql_for_postgres(stmt))
        return _PgCursor(cur, self._conn)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


class PostgresStore(Store):
    """Optional Postgres backend (psycopg v3 imported lazily).

    Same public API as Store, with qmark placeholders and SQLite DDL
    translated on the way in. SQLite remains the default and fully tested
    backend; enable Postgres with STOCK_DATABASE_URL. psycopg has no
    ``lastrowid``, so methods relying on it need ``RETURNING id``.
    """
    dialect = "postgres"

    def __init__(self, dsn):
        global psycopg
        try:
            import psycopg as _psycopg
            psycopg = _psycopg
        except ImportError as exc:
            raise RuntimeError(
                "STOCK_DATABASE_URL points at Postgres but 'psycopg' is not "
                "installed. Install with: pip install 'psycopg[binary]'") from exc
        self.dsn = str(dsn)
        self.path = self.dsn
        with self._connect() as conn:
            self.migrate(conn)
            self._migrate_workspace_columns(conn)
            self._backfill_workspaces(conn)
            self._backfill_workspace_columns(conn)

    @contextmanager
    def _connect(self):
        conn = _PgConnection(psycopg.connect(self.dsn))
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def get_store(path=None):
    """Factory: Postgres when STOCK_DATABASE_URL is a postgres URL, else SQLite."""
    import os
    url = os.environ.get("STOCK_DATABASE_URL", "").strip()
    if is_postgres_url(url):
        return PostgresStore(url)
    return Store(path or os.environ.get("STOCK_DB_PATH", "stock.db"))

