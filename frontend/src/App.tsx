import { useCallback, useEffect, useState } from "react";
import CandlestickChart, { type Candle } from "./components/CandlestickChart";
import { Badge } from "./components/ui/badge";
import { Button } from "./components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "./components/ui/card";
import { getBackendHealth, type BackendHealth } from "./lib/api";
import type { NiftyHorizon, NiftySection } from "./types";

const SECTIONS: { id: NiftySection; label: string }[] = [
  { id: "dashboard", label: "Overview" },
  { id: "predictions", label: "Predictions" },
  { id: "monitoring", label: "Monitoring" },
  { id: "intelligence", label: "Market context" },
  { id: "accuracy", label: "Accuracy" },
  { id: "strategy", label: "Strategy lab" },
];

const HORIZONS: { id: NiftyHorizon; label: string }[] = [
  { id: "15m", label: "15 min" },
  { id: "30m", label: "30 min" },
  { id: "60m", label: "60 min" },
  { id: "close", label: "Until close" },
];

// Preview-only values. Never treat these as observations from a market feed.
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

function marketMode(health: BackendHealth | null): string {
  if (!health) return "Unknown";
  if (health.mode.toLowerCase() === "simulated") return "Simulated";
  if (health.real_symbols > 0) return "Real sources configured";
  return "No real symbols";
}

export default function App() {
  const [section, setSection] = useState<NiftySection>("dashboard");
  const [horizon, setHorizon] = useState<NiftyHorizon>("30m");
  const [health, setHealth] = useState<BackendHealth | null>(null);
  const [apiState, setApiState] = useState<"checking" | "healthy" | "unavailable">("checking");
  const [apiError, setApiError] = useState("");
  const [lastChecked, setLastChecked] = useState<string>("Not checked yet");

  const checkBackend = useCallback(async () => {
    try {
      const result = await getBackendHealth();
      setHealth(result);
      setApiState("healthy");
      setApiError("");
    } catch (error) {
      setHealth(null);
      setApiState("unavailable");
      setApiError(error instanceof Error ? error.message : "Flask API is unreachable");
    }
    setLastChecked(new Date().toLocaleTimeString());
  }, []);

  useEffect(() => {
    void checkBackend();
    const interval = window.setInterval(() => void checkBackend(), 15_000);
    return () => window.clearInterval(interval);
  }, [checkBackend]);

  const apiVariant = apiState === "healthy" ? "success" : apiState === "checking" ? "secondary" : "warning";

  return (
    <div className="app-shell">
      <header className="app-header">
        <a className="brand" href="#dashboard" onClick={() => setSection("dashboard")}>
          <span className="brand-mark" aria-hidden="true">N</span>
          <span><strong>NIFTY</strong><small>Intelligence</small></span>
        </a>
        <Badge variant={apiVariant} aria-live="polite">API {apiState}</Badge>
        <nav className="app-nav" aria-label="Workspace sections">
          {SECTIONS.map((item) => (
            <Button
              key={item.id}
              variant={section === item.id ? "secondary" : "ghost"}
              aria-current={section === item.id ? "page" : undefined}
              onClick={() => setSection(item.id)}
            >
              {item.label}
            </Button>
          ))}
        </nav>
      </header>

      <main className="app-main">
        {section === "dashboard" ? (
          <>
            <div className="page-heading">
              <div>
                <p className="eyebrow">INDIA MARKET WORKSPACE</p>
                <h1>NIFTY 50</h1>
                <p className="muted">Market context and analysis in one place.</p>
              </div>
              <Button variant="outline" onClick={() => void checkBackend()}>Refresh API status</Button>
            </div>

            <div className="status-grid">
              <Card>
                <CardHeader><CardTitle>Backend API</CardTitle></CardHeader>
                <CardContent><Badge variant={apiVariant}>{apiState}</Badge><p>{apiError || "Flask health endpoint responded."}</p></CardContent>
              </Card>
              <Card>
                <CardHeader><CardTitle>Market mode</CardTitle></CardHeader>
                <CardContent><strong>{marketMode(health)}</strong><p>API health does not prove a live quote is fresh.</p></CardContent>
              </Card>
              <Card>
                <CardHeader><CardTitle>Real-source symbols</CardTitle></CardHeader>
                <CardContent><strong>{health?.real_symbols ?? "-"}</strong><p>Count reported by Flask.</p></CardContent>
              </Card>
              <Card>
                <CardHeader><CardTitle>Quote freshness</CardTitle></CardHeader>
                <CardContent><Badge variant="warning">Not reported</Badge><p>Per-symbol source timestamps are not part of this health response.</p></CardContent>
              </Card>
            </div>

            <Card className="chart-card">
              <CardHeader className="chart-card-header">
                <div><CardTitle>Price chart</CardTitle><p className="muted">Candlestick preview</p></div>
                <div className="horizon-list" aria-label="Chart horizon">
                  {HORIZONS.map((item) => (
                    <Button
                      key={item.id}
                      variant={horizon === item.id ? "secondary" : "ghost"}
                      aria-pressed={horizon === item.id}
                      onClick={() => setHorizon(item.id)}
                    >{item.label}</Button>
                  ))}
                </div>
              </CardHeader>
              <CardContent>
                <CandlestickChart candles={SAMPLE_CANDLES} symbol="NIFTY 50" horizon={horizon} isDemoData />
              </CardContent>
            </Card>
            <p className="last-checked">API last checked: {lastChecked}</p>
          </>
        ) : (
          <Card>
            <CardHeader><CardTitle>{SECTIONS.find((item) => item.id === section)?.label}</CardTitle></CardHeader>
            <CardContent><p className="muted">This workspace section is not connected to the Flask API yet.</p></CardContent>
          </Card>
        )}
      </main>
    </div>
  );
}

