import { useEffect, useRef, useState } from "react";

export interface Candle {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
}

interface CandlestickChartProps {
  candles: Candle[];
  symbol: string;
  horizon: string;
  isDemoData?: boolean;
}

const PAD = { top: 20, right: 72, bottom: 28, left: 12 };

export default function CandlestickChart({
  candles,
  symbol,
  horizon,
  isDemoData = false,
}: CandlestickChartProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [size, setSize] = useState({ width: 800, height: 340 });
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (rect && rect.width > 100) {
        setSize({ width: Math.floor(rect.width), height: 340 });
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || candles.length === 0) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = size.width * dpr;
    canvas.height = size.height * dpr;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const W = size.width;
    const H = size.height;
    const plotW = W - PAD.left - PAD.right;
    const plotH = H - PAD.top - PAD.bottom;

    ctx.fillStyle = "#131722";
    ctx.fillRect(0, 0, W, H);

    const rawMin = Math.min(...candles.map((c) => c.low));
    const rawMax = Math.max(...candles.map((c) => c.high));
    const padPrice = (rawMax - rawMin || 1) * 0.1;
    const minP = rawMin - padPrice;
    const maxP = rawMax + padPrice;
    const yOf = (p: number) => PAD.top + ((maxP - p) / (maxP - minP)) * plotH;
    const step = plotW / candles.length;
    const xOf = (i: number) => PAD.left + step * i + step / 2;

    // Grid + right price axis
    ctx.strokeStyle = "#2a2e39";
    ctx.fillStyle = "#787b86";
    ctx.font = "11px system-ui, sans-serif";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 5; i++) {
      const p = minP + ((maxP - minP) * i) / 5;
      const y = Math.round(yOf(p)) + 0.5;
      ctx.beginPath();
      ctx.moveTo(PAD.left, y);
      ctx.lineTo(W - PAD.right, y);
      ctx.stroke();
      ctx.fillText(p.toFixed(1), W - PAD.right + 8, y + 4);
    }

    // Time labels
    const labelStep = Math.max(1, Math.floor(candles.length / 6));
    candles.forEach((c, i) => {
      if (i % labelStep === 0 || i === candles.length - 1) {
        ctx.fillStyle = "#787b86";
        ctx.fillText(c.time, xOf(i) - 16, H - 8);
      }
    });

    // Candlesticks
    const bodyW = Math.max(4, Math.min(14, step * 0.62));
    candles.forEach((c, i) => {
      const x = xOf(i);
      const bull = c.close >= c.open;
      const color = bull ? "#089981" : "#f23645";
      ctx.strokeStyle = color;
      ctx.fillStyle = color;

      ctx.beginPath();
      ctx.moveTo(x, yOf(c.high));
      ctx.lineTo(x, yOf(c.low));
      ctx.stroke();

      const top = yOf(Math.max(c.open, c.close));
      const bot = yOf(Math.min(c.open, c.close));
      const h = Math.max(1.5, bot - top);
      ctx.fillRect(x - bodyW / 2, top, bodyW, h);
    });

    // Crosshair
    if (hoverIdx !== null && candles[hoverIdx]) {
      const c = candles[hoverIdx];
      const cx = xOf(hoverIdx);
      const cy = yOf(c.close);
      ctx.save();
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = "#787b86";
      ctx.beginPath();
      ctx.moveTo(cx, PAD.top);
      ctx.lineTo(cx, H - PAD.bottom);
      ctx.moveTo(PAD.left, cy);
      ctx.lineTo(W - PAD.right, cy);
      ctx.stroke();
      ctx.restore();

      // Active price tag
      ctx.fillStyle = "#2962ff";
      ctx.fillRect(W - PAD.right + 2, cy - 9, PAD.right - 4, 18);
      ctx.fillStyle = "#ffffff";
      ctx.fillText(c.close.toFixed(1), W - PAD.right + 8, cy + 4);
    }
  }, [candles, size, hoverIdx]);

  const active =
    hoverIdx !== null && candles[hoverIdx]
      ? candles[hoverIdx]
      : candles[candles.length - 1];
  const isUp = active ? active.close >= active.open : true;

  function handleMouseMove(ev: React.MouseEvent<HTMLCanvasElement>) {
    const rect = ev.currentTarget.getBoundingClientRect();
    const x = ev.clientX - rect.left - PAD.left;
    const plotW = size.width - PAD.left - PAD.right;
    if (x < 0 || x > plotW || candles.length === 0) {
      setHoverIdx(null);
      return;
    }
    const idx = Math.min(
      candles.length - 1,
      Math.max(0, Math.floor((x / plotW) * candles.length))
    );
    setHoverIdx(idx);
  }

  return (
    <div className="tv-chart-wrap" ref={wrapRef}>
      <div className="tv-ohlc-bar">
        <strong>
          {symbol} · {horizon}
        </strong>
        {active && (
          <span className={isUp ? "tv-up" : "tv-down"}>
            O {active.open.toFixed(2)} &nbsp;H {active.high.toFixed(2)} &nbsp;L{" "}
            {active.low.toFixed(2)} &nbsp;C {active.close.toFixed(2)}
          </span>
        )}
        {isDemoData && (
          <span className="tv-demo-pill">
            Sample Preview — Not Live Upstox Data
          </span>
        )}
      </div>
      <canvas
        ref={canvasRef}
        style={{ width: size.width, height: size.height, display: "block" }}
        onMouseMove={handleMouseMove}
        onMouseLeave={() => setHoverIdx(null)}
      />
    </div>
  );
}
