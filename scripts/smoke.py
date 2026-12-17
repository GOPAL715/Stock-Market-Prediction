"""End-to-end smoke test on a throwaway DB (simulated market, offline).

Exercises: auth -> watchlist -> portfolio -> alert(+notification) ->
prediction -> screener -> digest snapshot/compare -> export/import ->
CSV report -> backtest. Prints PASS lines; exits non-zero on failure.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import create_app  # noqa: E402
from market import MarketEngine  # noqa: E402


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        raise SystemExit(f"smoke failed: {name}")


def main():
    db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db.close()
    app = create_app(db_path=db.name, market=MarketEngine(), start_live=False)
    c = app.test_client()
    check("health public", c.get("/api/health").status_code == 200)
    check("unauth stocks blocked", c.get("/api/stocks").status_code == 401)
    c.post("/register", data={"username": "smoke", "password": "password123"})
    check("home after register", c.get("/").status_code == 200)
    c.post("/api/watchlist", json={"symbol": "AAPL"})
    c.post("/api/portfolio", json={"symbol": "AAPL", "qty": 2, "buy_price": 100})
    price = c.get("/api/stocks/NVDA").get_json()["price"]
    c.post("/api/alerts", json={"symbol": "NVDA", "condition": "below",
                                "target_price": round(price * 2, 2)})
    notes = c.get("/api/notifications").get_json()
    check("alert notification created", any(n["kind"] == "price_alert"
                                           for n in notes["notifications"]))
    pred = c.get("/api/stocks/AAPL/prediction").get_json()
    check("prediction payload", pred["symbol"] == "AAPL" and len(pred["predictions"]) == 4)
    scr = c.get("/api/screener?sector=Technology").get_json()
    check("screener sector filter", scr["count"] >= 1
          and all(r["sector"] == "Technology" for r in scr["results"]))
    snap = c.post("/api/digests/snapshot")
    check("digest snapshot", snap.status_code == 201)
    comp = c.get("/api/digests/compare").get_json()
    check("digest compare shape", "current" in comp and "comparison" in comp)
    bt = c.get("/api/stocks/AAPL/backtest?fast=10&slow=30").get_json()
    check("backtest", "final_value" in bt and len(bt["equity"]) > 10)
    trail = c.post("/api/alerts", json={"symbol": "MSFT", "condition": "trailing",
                                        "trailing_pct": 10})
    check("trailing alert creates", trail.status_code == 201
          and trail.get_json()["condition"] == "trailing")
    comp = c.get("/api/compare?symbols=AAPL,MSFT&range=6M").get_json()
    check("compare endpoint", set(comp["returns"]) == {"AAPL", "MSFT"})
    div = c.get("/api/portfolio/dividend-income").get_json()
    check("dividend income shape", "by_currency" in div)
    health = c.get("/api/portfolio/health").get_json()
    check("portfolio health shape", "by_currency" in health)
    check("index options page", c.get("/indices/options").status_code == 200)
    check("layouts page", c.get("/layouts").status_code == 200)
    check("stock page magnet toggle",
          "magnetToggle" in c.get("/stock/AAPL").get_data(as_text=True))
    check("btc quote", c.get("/api/stocks/BTCUSD").status_code == 200)
    check("corp actions unknown 404",
          c.get("/api/stocks/NOPE/corporate-actions").status_code == 404)
    check("quarterly/insider/holders unknown 404",
          all(c.get(f"/api/stocks/NOPE/{p}").status_code == 404
              for p in ("quarterly", "insider", "holders")))
    sa = c.post("/api/strategy-alerts", json={
        "symbol": "AAPL", "entry": "close > sma(close, 5)",
        "exit": "close < sma(close, 5)"})
    check("strategy alert create", sa.status_code == 201)
    check("strategy alert delete",
          c.delete(f"/api/strategy-alerts/{sa.get_json()['id']}").status_code == 200)
    check("oi-changes unknown 404",
          c.get("/api/stocks/NOPE/options/oi-changes").status_code == 404)
    oa = c.post("/api/oi-alerts", json={
        "symbol": "AAPL", "kind": "call", "direction": "above",
        "threshold_pct": 25})
    check("oi alert create/delete", oa.status_code == 201 and
          c.delete(f"/api/oi-alerts/{oa.get_json()['id']}").status_code == 200)
    lay = c.post("/api/layouts", json={
        "name": "smoke-layout", "params": {"s1": "AAPL", "range": "1M"}})
    check("saved layout create/delete", lay.status_code == 201 and
          c.delete(f"/api/layouts/{lay.get_json()['id']}").status_code == 200)
    wf = c.get("/api/stocks/AAPL/backtest/walkforward?strategy=sma&windows=3").get_json()
    check("walk-forward endpoint", "adaptive_summary" in wf
          and len(wf["adaptive_windows"]) == 3)
    lim = c.get("/api/stocks/AAPL/backtest?strategy=custom&entry=close%3E0"
                "&exec=open&limit=2&cps=0.05").get_json()
    check("ohlc limit/cps params", lim.get("limit_entry_pct") == 2.0
          and lim.get("commission_per_share") == 0.05)
    check("unknown index 404",
          c.get("/api/indices/FOO/options/chain").status_code == 404)
    brokers = c.get("/api/broker-credentials").get_json()
    check("broker credentials list", isinstance(brokers, list)
          and any(b["provider"] == "zerodha" for b in brokers))
    check("broker quote unconfigured",
          c.get("/api/broker-quote?symbol=AAPL").get_json().get("configured") is False)
    check("bhavcopy bad date 400",
          c.post("/api/data/bhavcopy", json={"date": "16-12-2026"}).status_code == 400)
    job = c.post("/api/jobs", json={"kind": "ping", "payload": {"x": 1}}).get_json()
    check("job queue ping", job.get("status") in ("done", "queued", "running"))
    warm_st = c.get("/api/screener/warm/status").get_json()
    check("warm status shape", "done" in warm_st and "total" in warm_st)
    fast_scr = c.get("/api/screener?fast=1&sector=Technology").get_json()
    check("fast screener", fast_scr.get("fast") is True
          and fast_scr["count"] >= 1
          and "predicted_price" not in fast_scr["results"][0])
    scr_csv = c.get("/api/screener?sector=Technology&format=csv")
    check("screener csv export", scr_csv.status_code == 200
          and "symbol" in scr_csv.get_data(as_text=True).splitlines()[0])
    csv_res = c.get("/api/reports/portfolio.csv")
    check("portfolio csv", csv_res.status_code == 200 and "AAPL" in csv_res.get_data(as_text=True))
    exported = c.get("/api/export").get_json()
    check("export contains watchlist", exported["watchlist"] == ["AAPL"])

    db2 = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db2.close()
    c2 = create_app(db_path=db2.name, market=MarketEngine(), start_live=False).test_client()
    c2.post("/register", data={"username": "smoke2", "password": "password123"})
    out = c2.post("/api/import", json=exported).get_json()
    check("import roundtrip", out["watchlist_added"] == 1 and out["holdings_imported"] == 1)
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
