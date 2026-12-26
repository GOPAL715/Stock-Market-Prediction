import { useCallback, useEffect, useState } from "react";
import CandlestickChart, { type Candle } from "./components/CandlestickChart";
import type { FeedStatus, NiftyHorizon, NiftySection } from "./types";

const SECTIONS: { id: NiftySection; label: string }[] = [
  { id: "dashboard", label: "NIFTY Dashboard" },
  { id: "predictions", label: "Predictions" },
  { id: "monitoring", label: "Live Monitoring" },
  { id: "intelligence", label: "Market Intelligence" },
  { id: "accuracy", label: "Accuracy Reports" },
  { id: "strategy", label: "Strategy Lab" },
];

const HORIZONS: { id: NiftyHorizon; label: string }[] = [
  { id: "15m", label: "15m" },
  { id: "30m", label: "30m" },
  { id: "60m", label: "60m" },
  { id: "close", label: "Until Close" },
];

// Clearly labelled sample candles for chart layout preview when live Upstox is not connected.
const SAMPLE_CANDLES: Candle[] = [
  { time: "09:15", open: 25790, high: 25820, low: 25775, close: 25810 },
  { time: "09:30", open: 25810, high: 25835, low: 25795, close: 25802 },
  { time: "09:45", open: 25802, high: 25848, low: 25798, close: 25840 },
  { time: "10:00", open: 25840, high: 25865, low: 25830, close: 25852 },
  { time: "10:15", open: 25852, high: 25870, low: 25825, close: 25834 },
  { time: "10:30", open: 25834, high: 25860, low: 25820, close: 25858 },
  { time: "10:45", open: 25858, high: 25892, low: 25850, close: 25884 },
  { time: "11:00", open: 25884, high: 25905, low: 25872, close: 25876 },
  { time: "11:15", open: 25876, high: 25898, low: 25864, close: 25890 },
  { time: "11:30", open: 25890, high: 25920, low: 25882, close: 25912 },
  { time: "11:45", open: 25912, high: 25930, low: 25895, close: 25904 },
  { time: "12:00", open: 25904, high: 25924, low: 25888, close: 25918 },
];

export default function App() {
  const [section, setSection] = useState<NiftySection>("dashboard");
  const [horizon, setHorizon] = useState<NiftyHorizon>("30m");
  const [feedStatus, setFeedStatus] = useState<FeedStatus>("DISCONNECTED");
  const [lastChecked, setLastChecked] = useState<string>("Not checked yet");
  const [backendMsg, setBackendMsg] = useState<string>(
    "Checking Flask backend at http://127.0.0.1:5000..."
  );

  const checkBackend = useCallback(async () => {
    try {
      const resp = await fetch("/api/health", { cache: "no-store" });
      if (resp.ok) {
        setFeedStatus("LIVE");
        setBackendMsg("Connected to Flask API (/api/health OK). Upstox live ticks are configured in Broker settings.");
      } else {
        setFeedStatus("STALE");
        setBackendMsg(`Flask API responded with HTTP ${resp.status}.`);
      }
    } catch {
      setFeedStatus("DISCONNECTED");
      setBackendMsg(
        "Flask backend not reachable at http://127.0.0.1:5000. Start it with: $env:STOCK_MARKET_MODE=\"simulated\"; .\\.venv\\Scripts\\python.exe app.py"
      );
    }
    setLastChecked(new Date().toLocaleTimeString());
  }, []);

  useEffect(() => {
    void checkBackend();
    const id = window.setInterval(() => {
      void checkBackend();
    }, 15000);
    return () => window.clearInterval(id);
  }, [checkBackend]);

  const badgeClass =
    feedStatus === "LIVE"
      ? "tv-badge live"
      : feedStatus === "STALE"
      ? "tv-badge stale"
      : "tv-badge disconnected";

  return (
    <>
      <header className="tv-topbar">
        <span className="tv-symbol">NIFTY 50 • NSE</span>
        <span className={badgeClass}>{feedStatus}</span>
        <span className="tv-muted">Pre-Market Outlook (8:45–9:15 AM IST)</span>
        <nav className="tv-nav" aria-label="NIFTY sections">
          {SECTIONS.map((s) => (
            <button
              key={s.id}
              type="button"
              className={`tv-btn ${section === s.id ? "active" : ""}`}
              onClick={() => setSection(s.id)}
            >
              {s.label}
            </button>
          ))}
        </nav>
      </header>

      <div className="tv-shell">
        <aside className="tv-rail" aria-label="Chart tools">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <title>Crosshair</title>
            <path d="M12 2v20M2 12h20" />
          </svg>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <title>Trendline</title>
            <path d="M4 20L20 4" />
          </svg>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <title>Candles</title>
            <path d="M9 4v16M15 6v12" />
          </svg>
        </aside>

        <main className="tv-main">
          {section === "dashboard" && (
            <>
              <section className="tv-card">
                <div className="tv-card-head">
                  <h2>NIFTY Dashboard</h2>
                  <button type="button" className="tv-btn" onClick={() => void checkBackend()}>
                    Refresh Status
                  </button>
                </div>
                <p className="tv-muted">{backendMsg}</p>
                <div className="tv-grid">
                  <div className="tv-stat">
                    <div className="tv-stat-label">Backend API</div>
                    <div className="tv-stat-value">{feedStatus}</div>
                  </div>
                  <div className="tv-stat">
                    <div className="tv-stat-label">Active Horizon</div>
                    <div className="tv-stat-value">{horizon}</div>
                  </div>
                  <div className="tv-stat">
                    <div className="tv-stat-label">Last Checked</div>
                    <div className="tv-stat-value">{lastChecked}</div>
                  </div>
                  <div className="tv-stat">
                    <div className="tv-stat-label">Mode</div>
                    <div className="tv-stat-value">Read-only / Paper</div>
                  </div>
                </div>
              </section>

              <section className="tv-card">
                <div className="tv-horizons">
                  {HORIZONS.map((h) => (
                    <button
                      key={h.id}
                      type="button"
                      className={`tv-btn ${horizon === h.id ? "active" : ""}`}
                      onClick={() => setHorizon(h.id)}
                    >
                      {h.label}
                    </button>
                  ))}
                </div>
                <CandlestickChart
                  candles={SAMPLE_CANDLES}
                  symbol="NIFTY 50"
                  horizon={horizon}
                  isDemoData
                />
              </section>
            </>
          )}

          {section === "predictions" && (
            <section className="tv-card">
              <h2>Predictions</h2>
              <div className="tv-horizons">
                {HORIZONS.map((h) => (
                  <button
                    key={h.id}
                    type="button"
                    className={`tv-btn ${horizon === h.id ? "active" : ""}`}
                    onClick={() => setHorizon(h.id)}
                  >
                    {h.label}
                  </button>
                ))}
              </div>
              <p className="tv-muted">
                Selected horizon: <strong>{horizon}</strong>. Backend status:{" "}
                <strong>{feedStatus}</strong>. Live intraday forecasts require an authenticated
                Upstox feed.
              </p>
            </section>
          )}

          {section === "monitoring" && (
            <section className="tv-card">
              <h2>Live Monitoring</h2>
              <p className="tv-muted">
                Active snapshots and invalidation events will appear here without mutating original
                forecasts.
              </p>
            </section>
          )}

          {section === "intelligence" && (
            <section className="tv-card">
              <h2>Market Intelligence</h2>
              <p className="tv-muted">
                EMA, RSI, ATR, OI, PCR, India VIX, and breadth context aligned by symbol, expiry,
                and timeframe.
              </p>
            </section>
          )}

          {section === "accuracy" && (
            <section className="tv-card">
              <h2>Accuracy Reports</h2>
              <p className="tv-muted">
                Reconciled ledger (directional, sideways, pending, no-signal, unevaluable), MFE/MAE,
                and failure tags.
              </p>
            </section>
          )}

          {section === "strategy" && (
            <section className="tv-card">
              <h2>Strategy Lab</h2>
              <p className="tv-muted">
                Out-of-sample walk-forward validation, A/B experiments, and cost-aware paper trade
                replay.
              </p>
            </section>
          )}
        </main>
      </div>
    </>
  );
}
