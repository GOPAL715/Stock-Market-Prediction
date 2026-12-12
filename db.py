"""SQLite persistence for the watchlist and portfolio holdings (stdlib only)."""

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS watchlist (
    symbol TEXT PRIMARY KEY,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS holdings (
    symbol TEXT PRIMARY KEY,
    qty REAL NOT NULL CHECK (qty > 0),
    avg_buy_price REAL NOT NULL CHECK (avg_buy_price > 0),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    condition TEXT NOT NULL CHECK (condition IN ('above', 'below')),
    target_price REAL NOT NULL CHECK (target_price > 0),
    note TEXT NOT NULL DEFAULT '',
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
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (symbol, as_of_date, horizon_days)
);
"""


class Store:
    def __init__(self, path="stock.db"):
        self.path = str(path)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    # -- watchlist -------------------------------------------------------
    def watchlist(self):
        with self._connect() as conn:
            return [r["symbol"] for r in conn.execute(
                "SELECT symbol FROM watchlist ORDER BY added_at, symbol")]

    def watchlist_add(self, symbol):
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO watchlist (symbol) VALUES (?)", (symbol,))

    def watchlist_remove(self, symbol):
        with self._connect() as conn:
            conn.execute("DELETE FROM watchlist WHERE symbol = ?", (symbol,))

    # -- portfolio ---------------------------------------------------------
    def holdings(self):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT symbol, qty, avg_buy_price FROM holdings ORDER BY symbol")]

    def holding_add(self, symbol, qty, buy_price):
        """Insert a holding, or average it into an existing one."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT qty, avg_buy_price FROM holdings WHERE symbol = ?",
                (symbol,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO holdings (symbol, qty, avg_buy_price) VALUES (?, ?, ?)",
                    (symbol, qty, buy_price))
            else:
                total_qty = row["qty"] + qty
                avg = (row["qty"] * row["avg_buy_price"] + qty * buy_price) / total_qty
                conn.execute(
                    "UPDATE holdings SET qty = ?, avg_buy_price = ?, "
                    "updated_at = CURRENT_TIMESTAMP WHERE symbol = ?",
                    (total_qty, round(avg, 4), symbol))

    def holding_remove(self, symbol):
        with self._connect() as conn:
            conn.execute("DELETE FROM holdings WHERE symbol = ?", (symbol,))

    # -- alerts ------------------------------------------------------------
    def alerts(self, active_only=False):
        sql = ("SELECT id, symbol, condition, target_price, note, active, "
               "triggered_at, triggered_price, created_at FROM alerts")
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY active DESC, created_at DESC, id DESC"
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(sql)]
        for r in rows:
            r["active"] = bool(r["active"])
        return rows

    def alert_add(self, symbol, condition, target_price, note=""):
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO alerts (symbol, condition, target_price, note) "
                "VALUES (?, ?, ?, ?)", (symbol, condition, target_price, note))
            alert_id = cur.lastrowid
        return self.alert(alert_id)

    def alert(self, alert_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, symbol, condition, target_price, note, active, "
                "triggered_at, triggered_price, created_at FROM alerts WHERE id = ?",
                (alert_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["active"] = bool(out["active"])
        return out

    def alert_remove(self, alert_id):
        with self._connect() as conn:
            conn.execute("DELETE FROM alerts WHERE id = ?", (alert_id,))

    def alert_mark_triggered(self, alert_id, price):
        with self._connect() as conn:
            conn.execute(
                "UPDATE alerts SET active = 0, triggered_at = CURRENT_TIMESTAMP, "
                "triggered_price = ? WHERE id = ?", (price, alert_id))

    def alert_deactivate(self, alert_id):
        with self._connect() as conn:
            conn.execute("UPDATE alerts SET active = 0 WHERE id = ?", (alert_id,))

    # -- prediction log -----------------------------------------------------
    def log_predictions(self, rows):
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO prediction_log "
                "(symbol, as_of_date, horizon_days, base_price, predicted_price, "
                "signal, confidence, source) VALUES "
                "(:symbol, :as_of_date, :horizon_days, :base_price, "
                ":predicted_price, :signal, :confidence, :source)", rows)

    def prediction_log(self):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT symbol, as_of_date, horizon_days, base_price, "
                "predicted_price, signal, confidence, source "
                "FROM prediction_log ORDER BY as_of_date, symbol, horizon_days")]

    def clear_backfill(self):
        """Delete backfilled rows (live rows are kept) — used to re-score
        history after a model change."""
        with self._connect() as conn:
            conn.execute("DELETE FROM prediction_log WHERE source = 'backfill'")

    def prediction_log_count(self):
        with self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM prediction_log").fetchone()[0]

    def alert_reactivate(self, alert_id):
        with self._connect() as conn:
            conn.execute(
                "UPDATE alerts SET active = 1, triggered_at = NULL, "
                "triggered_price = NULL WHERE id = ?", (alert_id,))
