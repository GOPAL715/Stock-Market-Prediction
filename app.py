"""Stock market tracker — Flask app.

Run:  python app.py   then open http://127.0.0.1:5000
Set STOCK_MARKET_MODE=simulated|auto|real to choose the data source
(default when run as a script: auto — Yahoo Finance where available,
simulated fallback per symbol).
"""

import os
import time

from flask import Flask, jsonify, render_template, request

from alerts import CONDITIONS, condition_met, enrich as enrich_alert
from db import Store
from market import MarketEngine
from prediction import HORIZONS, predict_symbol
from tracking import backfill as backfill_predictions
from tracking import evaluate as evaluate_log
from tracking import rows_from_payload


def create_app(db_path="stock.db", market=None, start_live=True,
               market_mode="simulated", fetcher=None):
    app = Flask(__name__)
    cache = None
    if market is None:
        if market_mode != "simulated":
            from realdata import PriceCache

            cache = PriceCache(db_path)  # shares stock.db with the Store
        market = MarketEngine(mode=market_mode, fetcher=fetcher, cache=cache)
    store = Store(db_path)
    app.config["MARKET"] = market
    app.config["STORE"] = store

    def evaluate_alerts_now():
        """Fire every active alert whose condition currently holds."""
        fired = []
        for alert in store.alerts(active_only=True):
            quote = market.get(alert["symbol"])
            if quote and condition_met(alert["condition"], quote["price"],
                                       alert["target_price"]):
                store.alert_mark_triggered(alert["id"], quote["price"])
                fired.append(alert["id"])
        return fired

    market.on_tick = evaluate_alerts_now
    app.config["EVALUATE_ALERTS"] = evaluate_alerts_now
    if start_live:
        market.start()

    # Predictions are recomputed at most once a minute per symbol
    # (live ticks arrive every few seconds; a forecast need not chase them).
    _pred_cache = {}

    def get_prediction(symbol):
        hit = _pred_cache.get(symbol)
        if hit and hit[0] > time.time():
            return hit[1]
        quote = market.get(symbol)
        payload = predict_symbol(symbol, market.closes(symbol),
                                 quote["price"], quote=quote)
        try:  # log the live forecast for later accuracy scoring (best-effort)
            dated = market.dated_closes(symbol)
            if dated:
                store.log_predictions(rows_from_payload(
                    symbol, payload, dated[-1][0], "live"))
        except Exception:
            pass
        _pred_cache[symbol] = (time.time() + 60, payload)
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

    @app.get("/screener")
    def screener_page():
        return render_template("screener.html")

    @app.get("/accuracy")
    def accuracy_page():
        return render_template("accuracy.html")

    # -- API: market data --------------------------------------------------
    @app.get("/api/health")
    def health():
        return jsonify(status="ok", symbols=len(market.symbols()),
                       mode=market.mode, real_symbols=len(market.real_symbols),
                       simulated_symbols=len(market.symbols()) - len(market.real_symbols),
                       cached_symbols=cache.count_symbols() if cache else 0)

    @app.get("/api/stocks")
    def api_stocks():
        rows = market.list_all(
            query=request.args.get("q", ""),
            sort=request.args.get("sort", "change_pct"),
            order=request.args.get("order", "desc"),
            market=request.args.get("market", "ALL"),
        )
        watched = set(store.watchlist())
        for row in rows:
            row["watched"] = row["symbol"] in watched
        return jsonify(rows)

    @app.get("/api/stocks/<symbol>")
    def api_stock(symbol):
        quote = market.get(symbol)
        if quote is None:
            return jsonify(error="Unknown symbol"), 404
        quote["watched"] = quote["symbol"] in store.watchlist()
        return jsonify(quote)

    @app.get("/api/stocks/<symbol>/history")
    def api_history(symbol):
        series = market.history(symbol, request.args.get("range", "1M"))
        if series is None:
            return jsonify(error="Unknown symbol"), 404
        return jsonify(series=series)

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
            payload = get_prediction(symbol.upper())
        except ValueError as exc:
            return jsonify(error=str(exc)), 422
        payload = {**payload, "selected_horizon_days": horizon,
                   "selected_signal": payload["signals"][str(horizon)]}
        return jsonify(payload)

    @app.get("/api/predictions")
    def api_predictions():
        market_filter = request.args.get("market", "ALL").upper()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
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
                "directional_accuracy_pct":
                    p["backtest"]["ensemble"]["directional_accuracy_pct"],
            })
        rows.sort(key=lambda r: r["change_pct"], reverse=True)
        return jsonify(horizon_days=horizon, market=market_filter, predictions=rows)

    # -- API: watchlist -----------------------------------------------------
    @app.get("/api/watchlist")
    def api_watchlist():
        return jsonify([market.get(s) for s in store.watchlist()
                        if market.get(s) is not None])

    @app.post("/api/watchlist")
    def api_watchlist_add():
        symbol = (request.get_json(silent=True) or {}).get("symbol", "")
        if not market.has(sym := str(symbol).upper()):
            return jsonify(error="Unknown symbol"), 400
        store.watchlist_add(sym)
        return jsonify(symbol=sym, watched=True), 201

    @app.delete("/api/watchlist/<symbol>")
    def api_watchlist_remove(symbol):
        store.watchlist_remove(symbol.upper())
        return jsonify(symbol=symbol.upper(), watched=False)

    # -- API: portfolio -------------------------------------------------------
    @app.get("/api/portfolio")
    def api_portfolio():
        holdings, total_value, total_cost = [], 0.0, 0.0
        for h in store.holdings():
            quote = market.get(h["symbol"])
            if quote is None:
                continue
            value = quote["price"] * h["qty"]
            cost = h["avg_buy_price"] * h["qty"]
            total_value += value
            total_cost += cost
            holdings.append({
                **h,
                "name": quote["name"],
                "currency": quote["currency"],
                "price": quote["price"],
                "value": round(value, 2),
                "pnl": round(value - cost, 2),
                "pnl_pct": round((value - cost) / cost * 100, 2) if cost else 0.0,
            })
        for h in holdings:
            h["weight_pct"] = round(h["value"] / total_value * 100, 2) if total_value else 0.0
        pnl = total_value - total_cost
        return jsonify(
            holdings=holdings,
            total_value=round(total_value, 2),
            total_cost=round(total_cost, 2),
            total_pnl=round(pnl, 2),
            total_pnl_pct=round(pnl / total_cost * 100, 2) if total_cost else 0.0,
        )

    @app.get("/api/portfolio/forecast")
    def api_portfolio_forecast():
        try:
            horizon = int(request.args.get("horizon", 30))
        except ValueError:
            horizon = None
        if horizon not in HORIZONS:
            return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        holdings, by_currency = [], {}
        for h in store.holdings():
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
        for bucket in by_currency.values():
            for key in ("value", "predicted_value", "low_value", "high_value"):
                bucket[key] = round(bucket[key], 2)
            bucket["change_pct"] = round(
                (bucket["predicted_value"] / bucket["value"] - 1) * 100, 2) \
                if bucket["value"] else 0.0
            bucket["forecast_change"] = round(
                bucket["predicted_value"] - bucket["value"], 2)
        holdings.sort(key=lambda r: r["predicted_value"], reverse=True)
        return jsonify(horizon_days=horizon, holdings=holdings,
                       by_currency=by_currency,
                       disclaimer="Statistical forecast — not financial advice.")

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
        store.holding_add(symbol, qty, buy_price)
        return jsonify(symbol=symbol, qty=qty, avg_buy_price=buy_price), 201

    @app.delete("/api/portfolio/<symbol>")
    def api_holding_remove(symbol):
        store.holding_remove(symbol.upper())
        return jsonify(symbol=symbol.upper(), removed=True)

    # -- API: price alerts -----------------------------------------------------
    def enriched_alerts():
        evaluate_alerts_now()
        return [enrich_alert(a, market.get(a["symbol"])) for a in store.alerts()]

    @app.get("/api/alerts")
    def api_alerts():
        return jsonify(enriched_alerts())

    @app.post("/api/alerts")
    def api_alert_add():
        data = request.get_json(silent=True) or {}
        symbol = str(data.get("symbol", "")).upper()
        condition = str(data.get("condition", "")).lower()
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        if condition not in CONDITIONS:
            return jsonify(error=f"condition must be one of {list(CONDITIONS)}"), 400
        try:
            target = float(data["target_price"])
        except (KeyError, TypeError, ValueError):
            return jsonify(error="target_price (number) is required"), 400
        if target <= 0:
            return jsonify(error="target_price must be positive"), 400
        alert = store.alert_add(symbol, condition, target,
                                str(data.get("note", ""))[:200])
        evaluate_alerts_now()  # fires immediately if the condition already holds
        return jsonify(enrich_alert(store.alert(alert["id"]),
                                    market.get(symbol))), 201

    @app.patch("/api/alerts/<int:alert_id>")
    def api_alert_patch(alert_id):
        if store.alert(alert_id) is None:
            return jsonify(error="Unknown alert"), 404
        data = request.get_json(silent=True) or {}
        if not isinstance(data.get("active"), bool):
            return jsonify(error="active (boolean) is required"), 400
        if data["active"]:
            store.alert_reactivate(alert_id)
            evaluate_alerts_now()
        else:
            store.alert_deactivate(alert_id)
        alert = store.alert(alert_id)
        return jsonify(enrich_alert(alert, market.get(alert["symbol"])))

    @app.delete("/api/alerts/<int:alert_id>")
    def api_alert_remove(alert_id):
        if store.alert(alert_id) is None:
            return jsonify(error="Unknown alert"), 404
        store.alert_remove(alert_id)
        return jsonify(id=alert_id, removed=True)

    # -- API: screener ---------------------------------------------------------
    @app.get("/api/screener")
    def api_screener():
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
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        market_filter = request.args.get("market", "ALL").upper()
        signal = request.args.get("signal", "any").lower()
        confidence = request.args.get("confidence", "any").lower()
        trend = request.args.get("trend", "any").lower()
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
        if sort not in {"change_pct", "price", "rsi_14", "day_change_pct"}:
            return jsonify(error="sort must be change_pct, price, rsi_14 or day_change_pct"), 400
        if min_rsi is not None and not 0 <= min_rsi <= 100:
            return jsonify(error="min_rsi must be between 0 and 100"), 400
        if max_rsi is not None and not 0 <= max_rsi <= 100:
            return jsonify(error="max_rsi must be between 0 and 100"), 400
        if min_rsi is not None and max_rsi is not None and min_rsi > max_rsi:
            return jsonify(error="min_rsi must not exceed max_rsi"), 400
        if min_change is not None and max_change is not None and min_change > max_change:
            return jsonify(error="min_change_pct must not exceed max_change_pct"), 400

        rows = []
        for quote in market.list_all(market=market_filter):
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
            if trend != "any" and ind["trend"].lower() != trend:
                continue
            if min_rsi is not None and ind["rsi_14"] < min_rsi:
                continue
            if max_rsi is not None and ind["rsi_14"] > max_rsi:
                continue
            if min_change is not None and e["change_pct"] < min_change:
                continue
            if max_change is not None and e["change_pct"] > max_change:
                continue
            rows.append({
                "symbol": quote["symbol"], "name": quote["name"],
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
                "data_source": quote["data_source"], "real": quote["real"],
            })
        rows.sort(key=lambda r: r[sort], reverse=(order != "asc"))
        return jsonify(horizon_days=horizon, market=market_filter,
                       count=len(rows), results=rows)

    # -- API: forecast accuracy tracking ----------------------------------------
    @app.get("/api/prediction-accuracy")
    def api_prediction_accuracy():
        market_filter = request.args.get("market", "ALL").upper()
        source = request.args.get("source", "any").lower()
        if market_filter not in {"ALL", "US", "IN"}:
            return jsonify(error="market must be ALL, US or IN"), 400
        if source not in {"any", "live", "backfill"}:
            return jsonify(error="source must be any, live or backfill"), 400
        horizon = request.args.get("horizon")
        if horizon not in (None, ""):
            try:
                horizon = int(horizon)
            except ValueError:
                horizon = None
            if horizon not in HORIZONS:
                return jsonify(error=f"horizon must be one of {list(HORIZONS)}"), 400
        if store.prediction_log_count() == 0:
            backfill_predictions(market, store)  # seed history on first use
        rows = store.prediction_log()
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
        return jsonify(market=market_filter, source=source,
                       horizon_days=horizon, **result)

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

    @app.errorhandler(404)
    def not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify(error="Not found"), 404
        return "Not found", 404

    return app


app = create_app()


if __name__ == "__main__":
    # Import-safe simulated app above is only a placeholder; running the
    # script serves the configured mode (auto = real Yahoo data where
    # available, simulated fallback per symbol).
    mode = os.environ.get("STOCK_MARKET_MODE", "auto")
    app = create_app(market_mode=mode)
    app.run(debug=True, port=5000)
