"use strict";
/** Minimal dependency-free charts: line (with optional dashed forecast and
 *  SMA overlays) and candlesticks, both with hover crosshair.
 *  smaLines: [{values: [number|null aligned to series], color, label}] */

const PAD = { l: 8, r: 64, t: 14, b: 26 };

function _grid(ctx, W, H, min, max, y, log) {
  const span = max - min || 1;
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  for (let i = 0; i <= 4; i++) {
    const v = log && min > 0 ? min * Math.pow(max / min, i / 4) : min + (span * i) / 4;
    const yy = y(v);
    ctx.beginPath(); ctx.moveTo(PAD.l, yy); ctx.lineTo(W - PAD.r, yy); ctx.stroke();
    ctx.fillText(v.toFixed(2), W - PAD.r + 8, yy + 4);
  }
}

function _drawSMA(ctx, x, y, smaLines) {
  (smaLines || []).forEach((line, idx) => {
    ctx.beginPath();
    let started = false;
    line.values.forEach((v, i) => {
      if (v === null || v === undefined) return;
      started ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v));
      started = true;
    });
    ctx.strokeStyle = line.color; ctx.lineWidth = 1.5; ctx.stroke();
    ctx.fillStyle = line.color;
    ctx.fillText(line.label, PAD.l + 8, PAD.t + 12 + idx * 14);
  });
}

const FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];

function _drawDrawings(ctx, x, y, drawings) {
  const COLORS = { trend: "#58a6ff", hline: "#d29922", fib: "#bc8cff",
                   rect: "#f778ba", measure: "#e6edf3", text: "#2ea043" };
  for (const d of drawings || []) {
    const col = COLORS[d.type] || "#58a6ff";
    ctx.strokeStyle = col; ctx.fillStyle = col; ctx.lineWidth = 1.5;
    ctx.font = "11px system-ui"; ctx.setLineDash([]);
    if (d.type === "pending") {
      ctx.beginPath(); ctx.arc(x(d.i1), y(d.v1), 5, 0, Math.PI * 2); ctx.stroke();
      continue;
    }
    if (d.type === "hline") {
      ctx.setLineDash([6, 4]);
      ctx.beginPath(); ctx.moveTo(x(0), y(d.v1)); ctx.lineTo(x(d.i2 ?? d.i1), y(d.v1)); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillText(d.label || d.v1.toFixed(2), x(0) + 6, y(d.v1) - 5);
      continue;
    }
    if (d.type === "text") {
      ctx.fillText(d.label || "", x(d.i1) + 4, y(d.v1) - 6);
      continue;
    }
    const x1 = x(d.i1), y1 = y(d.v1), x2 = x(d.i2), y2 = y(d.v2);
    if (d.type === "trend") {
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      [ [x1, y1], [x2, y2] ].forEach(([px, py]) => {
        ctx.beginPath(); ctx.arc(px, py, 3.5, 0, Math.PI * 2); ctx.fill();
      });
    } else if (d.type === "rect") {
      ctx.fillStyle = "rgba(247,120,186,.14)";
      ctx.fillRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1));
      ctx.strokeStyle = col; ctx.strokeRect(Math.min(x1, x2), Math.min(y1, y2),
                                            Math.abs(x2 - x1), Math.abs(y2 - y1));
    } else if (d.type === "fib") {
      for (const r of FIB_LEVELS) {
        const v = d.v1 + (d.v2 - d.v1) * r, yy = y(v);
        ctx.globalAlpha = r === 0 || r === 1 ? 1 : 0.75;
        ctx.beginPath(); ctx.moveTo(x1, yy); ctx.lineTo(x2, yy); ctx.stroke();
        ctx.fillText(`${(r * 100).toFixed(1)}% · ${v.toFixed(2)}`, x2 + 5, yy + 4);
      }
      ctx.globalAlpha = 1;
    } else if (d.type === "measure") {
      ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      ctx.setLineDash([]);
      const dv = d.v2 - d.v1, pct = d.v1 ? (dv / d.v1) * 100 : 0;
      ctx.fillStyle = "#e6edf3";
      ctx.fillText(`${dv >= 0 ? "+" : ""}${dv.toFixed(2)} (${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%) · ${Math.abs(d.i2 - d.i1)} bars`,
                   Math.min(x1, x2) + 4, Math.min(y1, y2) - 6);
    }
  }
}

function _invertY(min, max, useLog, mainBottom) {
  const span = max - min || 1;
  return (py) => {
    const f = 1 - (py - PAD.t) / Math.max(1, mainBottom - PAD.t);
    return useLog && min > 0 ? min * Math.pow(max / min, f) : min + f * span;
  };
}

function _smaMinMax(seriesValues, smaLines) {
  const vals = [...seriesValues];
  (smaLines || []).forEach((l) => l.values.forEach((v) => { if (v != null) vals.push(v); }));
  return [Math.min(...vals), Math.max(...vals)];
}

// Visible index window for pinch-zoom / two-finger pan (0-based, inclusive).
function _viewFor(canvas, count) {
  const last = Math.max(0, count - 1);
  const v = canvas._view;
  if (!v) return { start: 0, end: last };
  const start = Math.max(0, Math.min(v.start, last));
  const end = Math.max(start + 1, Math.min(v.end, last));
  return { start, end };
}

function _installZoom(canvas, redraw, count) {
  canvas._viewCount = count;
  canvas._redraw = redraw;
  if (!canvas._view) canvas._view = { start: 0, end: Math.max(0, count - 1) };
}

function _drawVolume(ctx, series, xCenter, barW, top, bottom) {
  const vols = series.map((p) => p.volume || 0);
  const maxV = Math.max(...vols);
  if (!maxV) return;
  ctx.fillStyle = "#8b98a5"; ctx.font = "11px system-ui";
  ctx.fillText("Vol", PAD.l + 4, top + 11);
  series.forEach((p, i) => {
    const h = (p.volume / maxV) * (bottom - top);
    const up = p.open !== undefined ? p.close >= p.open
      : i === 0 || p.close >= series[i - 1].close;
    ctx.fillStyle = up ? "rgba(46,160,67,.65)" : "rgba(218,54,51,.65)";
    ctx.fillRect(xCenter(i) - barW / 2, bottom - h, Math.max(1, barW), h);
  });
}

/* Minimal formula evaluator for custom indicators. Grammar:
   expr := term (('+'|'-') term)*; term := factor (('*'|'/') factor)*;
   factor := number | field | fn(args) | '(' expr ')' | '-' factor.
   Fields: open high low close volume. Functions: sma(x,n), ema(x,n), abs(x).
   Values are per-bar arrays; scalars broadcast. No eval() — CSP-safe. */
function evalFormula(expr, series) {
  const src = String(expr || "").trim();
  if (!src || src.length > 200) throw new Error("formula too long");
  const n = series.length;
  const fields = {
    open: series.map((p) => p.open ?? p.close), high: series.map((p) => p.high ?? p.close),
    low: series.map((p) => p.low ?? p.close), close: series.map((p) => p.close),
    volume: series.map((p) => p.volume || 0),
  };
  const toks = [];
  let i = 0;
  while (i < src.length) {
    const ch = src[i];
    if (ch === " " || ch === "\t") { i++; continue; }
    if ("+-*/(),".includes(ch)) { toks.push({ t: ch }); i++; continue; }
    if (/[0-9.]/.test(ch)) {
      let j = i;
      while (j < src.length && /[0-9.]/.test(src[j])) j++;
      const v = parseFloat(src.slice(i, j));
      if (!Number.isFinite(v)) throw new Error("bad number");
      toks.push({ t: "num", v }); i = j; continue;
    }
    if (/[A-Za-z_]/.test(ch)) {
      let j = i;
      while (j < src.length && /[A-Za-z0-9_]/.test(src[j])) j++;
      toks.push({ t: "id", v: src.slice(i, j).toLowerCase() }); i = j; continue;
    }
    throw new Error(`unexpected character: ${ch}`);
  }
  let pos = 0;
  const peek = () => toks[pos];
  const asArr = (v) => (Array.isArray(v) ? v : new Array(n).fill(v));
  const binop = (a, b, f) => {
    const A = asArr(a), B = asArr(b), out = new Array(n).fill(null);
    for (let k = 0; k < n; k++) {
      if (A[k] == null || B[k] == null) continue;
      const r = f(A[k], B[k]);
      out[k] = Number.isFinite(r) ? r : null;
    }
    return out;
  };
  const smaArr = (arr, period) => arr.map((_, k) => {
    if (k + 1 < period) return null;
    let s = 0;
    for (let j = k - period + 1; j <= k; j++) { if (arr[j] == null) return null; s += arr[j]; }
    return s / period;
  });
  const emaArr = (arr, period) => {
    const kk = 2 / (period + 1);
    const out = new Array(n).fill(null);
    let seed = null, cnt = 0, sum = 0;
    arr.forEach((v, k) => {
      if (v == null) return;
      if (seed === null) { sum += v; cnt++; if (cnt === period) { seed = sum / period; out[k] = seed; } }
      else { seed = v * kk + seed * (1 - kk); out[k] = seed; }
    });
    return out;
  };
  function parseExpr() {
    let left = parseTerm();
    while (peek() && (peek().t === "+" || peek().t === "-")) {
      const op = toks[pos++].t;
      const right = parseTerm();
      left = binop(left, right, op === "+" ? (a, b) => a + b : (a, b) => a - b);
    }
    return left;
  }
  function parseTerm() {
    let left = parseFactor();
    while (peek() && (peek().t === "*" || peek().t === "/")) {
      const op = toks[pos++].t;
      const right = parseFactor();
      left = binop(left, right, op === "*" ? (a, b) => a * b : (a, b) => (b === 0 ? NaN : a / b));
    }
    return left;
  }
  function parseFactor() {
    const tk = peek();
    if (!tk) throw new Error("unexpected end of formula");
    if (tk.t === "-") { pos++; return binop(parseFactor(), -1, (a, b) => a * b); }
    if (tk.t === "(") {
      pos++; const v = parseExpr();
      if (!peek() || peek().t !== ")") throw new Error("missing )");
      pos++; return v;
    }
    if (tk.t === "num") { pos++; return tk.v; }
    if (tk.t === "id") {
      pos++;
      if (peek() && peek().t === "(") {
        pos++;
        const args = [];
        if (!(peek() && peek().t === ")")) {
          args.push(parseExpr());
          while (peek() && peek().t === ",") { pos++; args.push(parseExpr()); }
        }
        if (!peek() || peek().t !== ")") throw new Error("missing )");
        pos++;
        const fn = tk.v;
        if (!Array.isArray(args[0])) throw new Error("function needs a series");
        if (fn === "abs") return asArr(args[0]).map((v) => (v == null ? null : Math.abs(v)));
        const per = args[1];
        if (typeof per !== "number" || !Number.isInteger(per) || per < 1 || per > 500)
          throw new Error("period must be an integer 1..500");
        if (fn === "sma") return smaArr(asArr(args[0]), per);
        if (fn === "ema") return emaArr(asArr(args[0]), per);
        throw new Error(`unknown function: ${fn}`);
      }
      if (!(tk.v in fields)) throw new Error(`unknown field: ${tk.v}`);
      return fields[tk.v];
    }
    throw new Error(`unexpected token: ${tk.t}`);
  }
  const result = parseExpr();
  if (pos < toks.length) throw new Error("trailing characters in formula");
  return asArr(result);
}

/* Options strategy payoff at expiry. Legs: {side:+1 buy/-1 sell,
   type:'call'|'put', strike, qty, premium (per-share price paid/received)}. */
function payoffAt(legs, spot) {
  let p = 0;
  for (const leg of legs || []) {
    const intrinsic = leg.type === "call"
      ? Math.max(spot - leg.strike, 0) : Math.max(leg.strike - spot, 0);
    p += leg.side * leg.qty * (intrinsic - leg.premium);
  }
  return p;
}

function _erf(x) {
  const s = x < 0 ? -1 : 1;
  x = Math.abs(x);
  const t = 1 / (1 + 0.3275911 * x);
  const poly = ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t;
  return s * (1 - poly * Math.exp(-x * x));
}

function _normCdf(x) { return 0.5 * (1 + _erf(x / Math.SQRT2)); }

/* Black-Scholes call/put price (r=0). ivPct like 25 for 25%. */
function bsPrice(spot, K, days, ivPct, isCall) {
  const T = Math.max(days, 0) / 365;
  if (T <= 0 || !(ivPct > 0) || !(spot > 0) || !(K > 0))
    return isCall ? Math.max(spot - K, 0) : Math.max(K - spot, 0);
  const sig = ivPct / 100;
  const d1 = (Math.log(spot / K) + 0.5 * sig * sig * T) / (sig * Math.sqrt(T));
  const d2 = d1 - sig * Math.sqrt(T);
  return isCall ? spot * _normCdf(d1) - K * _normCdf(d2)
    : K * _normCdf(-d2) - spot * _normCdf(-d1);
}

/* Portfolio value at a future spot when `days` remain to expiry:
   legs carry the premium paid/received locked at build time. */
function payoffAtTime(legs, spot, days, ivPct) {
  let p = 0;
  for (const leg of legs || []) {
    const px = bsPrice(spot, leg.strike, days, ivPct, leg.type === "call");
    p += leg.side * leg.qty * (px - leg.premium);
  }
  return p;
}

function payoffBreakevens(legs, lo, hi) {
  const roots = [];
  const N = 400;
  let prevS = lo, prevP = payoffAt(legs, lo);
  for (let i = 1; i <= N; i++) {
    const s = lo + ((hi - lo) * i) / N;
    const p = payoffAt(legs, s);
    if (prevP === 0) roots.push(prevS);
    else if (p === 0 || prevP * p < 0) {
      let a = prevS, b = s, fa = prevP;
      for (let k = 0; k < 50; k++) {
        const m = (a + b) / 2, fm = payoffAt(legs, m);
        if (fa * fm <= 0) b = m; else { a = m; fa = fm; }
      }
      roots.push((a + b) / 2);
    }
    prevS = s; prevP = p;
  }
  return roots;
}

function drawChart(canvas, series, onHover, forecast, smaLines, fan, markers, logScale, drawings, focusIndex) {
  const draws = canvas._drawings || drawings || [];
  canvas._drawings = draws;
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  const values = series.map((p) => p.close);
  const fc = forecast && forecast.length ? forecast : [];
  const all = values.concat(fc);
  const view = _viewFor(canvas, all.length);
  const spanIdx = Math.max(1, view.end - view.start);
  const visibleSma = (smaLines || []).map(
    (l) => ({ ...l, values: l.values.slice(view.start, view.end + 1) }));
  let [min, max] = _smaMinMax(all.slice(view.start, view.end + 1), visibleSma);
  if (fan && fan.length) {
    min = Math.min(min, ...fan.map((f) => f.p10));
    max = Math.max(max, ...fan.map((f) => f.p90));
  }
  const span = max - min || 1;
  const x = (i) => PAD.l + ((i - view.start) / spanIdx) * (W - PAD.l - PAD.r);
  const hasVol = series.some((p) => p.volume > 0);
  const volH = hasVol ? Math.round((H - PAD.t - PAD.b) * 0.16) : 0;
  const mainBottom = H - PAD.b - (hasVol ? volH + 8 : 0);
  const useLog = !!logScale && min > 0 && max > min;
  const y = useLog
    ? (v) => PAD.t + (1 - (Math.log10(Math.max(v, 1e-9)) - Math.log10(min))
        / (Math.log10(max) - Math.log10(min))) * (mainBottom - PAD.t)
    : (v) => PAD.t + (1 - (v - min) / span) * (mainBottom - PAD.t);
  const up = values[values.length - 1] >= values[0];
  const color = up ? "#2ea043" : "#da3633";
  canvas._chartScale = {
    count: all.length,
    view,
    invertX: (px) => view.start + ((px - PAD.l) / (W - PAD.l - PAD.r)) * spanIdx,
    invertY: _invertY(min, max, useLog, mainBottom),
  };

  ctx.clearRect(0, 0, W, H);
  _grid(ctx, W, H, min, max, y, useLog);

  ctx.beginPath();
  values.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v))));
  ctx.lineTo(x(values.length - 1), mainBottom); ctx.lineTo(x(0), mainBottom); ctx.closePath();
  const grad = ctx.createLinearGradient(0, PAD.t, 0, mainBottom);
  grad.addColorStop(0, up ? "rgba(46,160,67,.35)" : "rgba(218,54,51,.35)");
  grad.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = grad; ctx.fill();

  ctx.beginPath();
  values.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v))));
  ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke();

  _drawSMA(ctx, x, y, smaLines);

  if (hasVol) {
    ctx.strokeStyle = "#2a343f";
    ctx.beginPath(); ctx.moveTo(PAD.l, mainBottom + 4); ctx.lineTo(W - PAD.r, mainBottom + 4); ctx.stroke();
    const slotW = (W - PAD.l - PAD.r) / Math.max(1, spanIdx);
    _drawVolume(ctx, series, x, Math.max(1, slotW * 0.7), mainBottom + 8, H - PAD.b);
  }

  if (fan && fan.length) {
    ctx.beginPath();
    fan.forEach((f, j) => {
      const xx = x(values.length + j);
      j ? ctx.lineTo(xx, y(f.p90)) : ctx.moveTo(xx, y(f.p90));
    });
    for (let j = fan.length - 1; j >= 0; j--) {
      ctx.lineTo(x(values.length + j), y(fan[j].p10));
    }
    ctx.closePath();
    ctx.fillStyle = "rgba(210,153,34,.15)";
    ctx.fill();
    ctx.beginPath();
    fan.forEach((f, j) => {
      const xx = x(values.length + j);
      j ? ctx.lineTo(xx, y(f.p50)) : ctx.moveTo(xx, y(f.p50));
    });
    ctx.strokeStyle = "#d29922"; ctx.lineWidth = 1.5; ctx.setLineDash([4, 4]); ctx.stroke();
    ctx.setLineDash([]);
  }

  if (fc.length) {
    ctx.beginPath();
    ctx.moveTo(x(values.length - 1), y(values[values.length - 1]));
    fc.forEach((v, j) => ctx.lineTo(x(values.length + j), y(v)));
    ctx.strokeStyle = "#d29922"; ctx.lineWidth = 2; ctx.setLineDash([6, 5]); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#d29922"; ctx.font = "12px system-ui";
    ctx.fillText("forecast →", x(values.length) + 4, y(fc[fc.length - 1]) - 8);
  }

  (markers || []).forEach((m) => {
    if (m.index == null || m.index < 0 || m.index >= all.length) return;
    const xx = x(m.index);
    ctx.strokeStyle = m.color || "#f85149";
    ctx.setLineDash([3, 3]);
    if (m.tick) {  // historical event: short tick at the top, no label
      ctx.beginPath(); ctx.moveTo(xx, PAD.t); ctx.lineTo(xx, PAD.t + 9); ctx.stroke();
    } else {
      ctx.beginPath(); ctx.moveTo(xx, PAD.t); ctx.lineTo(xx, mainBottom); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = m.color || "#f85149"; ctx.font = "12px system-ui";
      ctx.fillText(m.label || "", xx + 4, PAD.t + 12);
    }
    ctx.setLineDash([]);
  });

  _drawDrawings(ctx, x, y, draws);

  if (focusIndex != null && focusIndex >= 0 && focusIndex < values.length) {
    ctx.strokeStyle = "#8b98a5"; ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.moveTo(x(focusIndex), PAD.t); ctx.lineTo(x(focusIndex), mainBottom); ctx.stroke();
    ctx.setLineDash([]);
    ctx.beginPath(); ctx.arc(x(focusIndex), y(values[focusIndex]), 4, 0, Math.PI * 2);
    ctx.fillStyle = "#e6edf3"; ctx.fill();
  }

  canvas.onmousemove = (e) => {
    const rect = canvas.getBoundingClientRect(), sx = (e.clientX - rect.left) * (W / rect.width);
    const i = Math.max(0, Math.min(values.length - 1,
      Math.round(view.start + ((sx - PAD.l) / (W - PAD.l - PAD.r)) * spanIdx)));
    drawChart(canvas, series, onHover, fc, smaLines, fan, markers, useLog, draws, null);
    ctx.beginPath(); ctx.arc(x(i), y(values[i]), 4, 0, Math.PI * 2);
    ctx.fillStyle = color; ctx.fill();
    onHover && onHover(series[i]);
  };
  canvas.onmouseleave = () => { drawChart(canvas, series, null, fc, smaLines, fan, markers, useLog, draws, focusIndex ?? null); onHover && onHover(null); };
  _installZoom(canvas, () => drawChart(canvas, series, onHover, forecast, smaLines,
    fan, markers, logScale, draws, focusIndex), all.length);
}

function drawCandles(canvas, series, onHover, smaLines, markers, logScale, drawings, focusIndex) {
  const draws = canvas._drawings || drawings || [];
  canvas._drawings = draws;
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  const view = _viewFor(canvas, series.length);
  const spanIdx = Math.max(1, view.end - view.start);
  const visible = series.slice(view.start, view.end + 1);
  const visibleSma = (smaLines || []).map(
    (l) => ({ ...l, values: l.values.slice(view.start, view.end + 1) }));
  const [min, max] = _smaMinMax(
    visible.flatMap((p) => [p.low, p.high]), visibleSma);
  const span = max - min || 1;
  const slot = (W - PAD.l - PAD.r) / (spanIdx + 1);
  const x = (i) => PAD.l + slot * (i - view.start + 0.5);
  const hasVol = series.some((p) => p.volume > 0);
  const volH = hasVol ? Math.round((H - PAD.t - PAD.b) * 0.16) : 0;
  const mainBottom = H - PAD.b - (hasVol ? volH + 8 : 0);
  const useLog = !!logScale && min > 0 && max > min;
  const y = useLog
    ? (v) => PAD.t + (1 - (Math.log10(Math.max(v, 1e-9)) - Math.log10(min))
        / (Math.log10(max) - Math.log10(min))) * (mainBottom - PAD.t)
    : (v) => PAD.t + (1 - (v - min) / span) * (mainBottom - PAD.t);
  const bodyW = Math.max(1, slot * 0.65);
  canvas._chartScale = {
    count: series.length,
    view,
    invertX: (px) => view.start + (px - PAD.l) / slot - 0.5,
    invertY: _invertY(min, max, useLog, mainBottom),
  };

  ctx.clearRect(0, 0, W, H);
  _grid(ctx, W, H, min, max, y, useLog);

  series.forEach((p, i) => {
    const up = p.close >= p.open;
    const color = up ? "#2ea043" : "#da3633";
    ctx.strokeStyle = color; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x(i), y(p.high)); ctx.lineTo(x(i), y(p.low)); ctx.stroke();
    ctx.fillStyle = color;
    const top = y(Math.max(p.open, p.close));
    const height = Math.max(1, Math.abs(y(p.open) - y(p.close)));
    ctx.fillRect(x(i) - bodyW / 2, top, bodyW, height);
  });

  _drawSMA(ctx, x, y, smaLines);

  (markers || []).forEach((m) => {
    if (m.index == null || m.index < 0 || m.index >= series.length) return;
    ctx.strokeStyle = m.color || "#f85149";
    ctx.beginPath(); ctx.moveTo(x(m.index), PAD.t); ctx.lineTo(x(m.index), PAD.t + 9); ctx.stroke();
  });

  if (hasVol) {
    ctx.strokeStyle = "#2a343f";
    ctx.beginPath(); ctx.moveTo(PAD.l, mainBottom + 4); ctx.lineTo(W - PAD.r, mainBottom + 4); ctx.stroke();
    _drawVolume(ctx, series, x, bodyW, mainBottom + 8, H - PAD.b);
  }

  _drawDrawings(ctx, x, y, draws);

  if (focusIndex != null && focusIndex >= 0 && focusIndex < series.length) {
    ctx.strokeStyle = "#8b98a5"; ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.moveTo(x(focusIndex), PAD.t); ctx.lineTo(x(focusIndex), mainBottom); ctx.stroke();
    ctx.setLineDash([]);
    ctx.beginPath(); ctx.arc(x(focusIndex), y(series[focusIndex].close), 4, 0, Math.PI * 2);
    ctx.fillStyle = "#e6edf3"; ctx.fill();
  }

  canvas.onmousemove = (e) => {
    const rect = canvas.getBoundingClientRect(), sx = (e.clientX - rect.left) * (W / rect.width);
    const i = Math.max(0, Math.min(series.length - 1,
      Math.floor(view.start + (sx - PAD.l) / slot)));
    drawCandles(canvas, series, onHover, smaLines, markers, useLog, draws, null);
    ctx.beginPath(); ctx.arc(x(i), y(series[i].close), 4, 0, Math.PI * 2);
    ctx.fillStyle = "#e6edf3"; ctx.fill();
    onHover && onHover(series[i]);
  };
  canvas.onmouseleave = () => { drawCandles(canvas, series, null, smaLines, markers, useLog, draws, focusIndex ?? null); onHover && onHover(null); };
  _installZoom(canvas, () => drawCandles(canvas, series, onHover, smaLines,
    markers, logScale, draws, focusIndex), series.length);
}

// Touch & Pointer Events for chart canvases (3.1): pinch-zoom, two-finger
// pan and double-tap reset. `touch-action: pan-y` keeps vertical page
// scrolling while horizontal/pinch gestures are handled here.
(function () {
  const MIN_SPAN = 10;

  function clampView(start, end, count) {
    const last = Math.max(0, count - 1);
    const minSpan = Math.min(last, MIN_SPAN);
    let s = Math.max(0, Math.min(start, last)), e = Math.min(last, Math.max(end, s + 1));
    if (e - s < minSpan) {
      const mid = (s + e) / 2;
      s = Math.max(0, mid - minSpan / 2);
      e = Math.min(last, s + minSpan);
      s = Math.max(0, e - minSpan);
    }
    return { start: s, end: e };
  }

  function attachTouchGestures(canvas) {
    if (!canvas || canvas.dataset.touchBound) return;
    canvas.dataset.touchBound = "1";
    canvas.style.touchAction = "pan-y";
    const pointers = new Map();
    let base = null, lastDist = null, lastMid = null, lastTap = 0;
    let multiTouch = false;

    function reset() {
      if (!canvas._redraw) return;
      canvas._view = { start: 0, end: Math.max(0, canvas._viewCount - 1) };
      canvas._redraw();
    }

    canvas.addEventListener("pointerdown", function (e) {
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2 && canvas._view) {
        multiTouch = true;
        base = { ...canvas._view };
        lastDist = null;
        lastMid = null;
      }
    });

    canvas.addEventListener("pointermove", function (e) {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size !== 2 || !base || !canvas._redraw) return;
      const pts = Array.from(pointers.values());
      const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      const mid = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
      if (lastDist && lastMid) {
        const rect = canvas.getBoundingClientRect();
        const plotW = Math.max(1, rect.width - PAD.l - PAD.r);
        const span = Math.max(1, base.end - base.start);
        const pxPerIdx = plotW / span;
        const anchor = base.start + (mid.x - rect.left - PAD.l) / pxPerIdx;
        const zoomed = Math.max(MIN_SPAN, Math.min(canvas._viewCount - 1, span * (lastDist / dist)));
        const panIdx = -(mid.x - lastMid.x) / pxPerIdx;  // fingers right -> show older
        const start = anchor - (anchor - base.start) * (zoomed / span) + panIdx;
        canvas._view = clampView(start, start + zoomed, canvas._viewCount);
        canvas._redraw();
      }
      lastDist = dist;
      lastMid = mid;
    });

    function clear(e) {
      pointers.delete(e.pointerId);
      if (pointers.size < 2) { base = null; lastDist = null; lastMid = null; }
    }
    canvas.addEventListener("pointerup", clear);
    canvas.addEventListener("pointercancel", clear);

    // Double-tap / double-click resets to the full range.
    canvas.addEventListener("pointerup", function (e) {
      if (e.pointerType === "mouse") return;
      // The second finger lifting after a pinch/pan is not a second tap.
      if (multiTouch) {
        if (pointers.size === 0) { multiTouch = false; lastTap = 0; }
        return;
      }
      const now = Date.now();
      if (now - lastTap < 320) reset();
      lastTap = now;
    });
    canvas.addEventListener("dblclick", reset);
  }

  if (typeof document !== "undefined") {
    document.addEventListener("DOMContentLoaded", function () {
      document.querySelectorAll("canvas").forEach(attachTouchGestures);
    });
  }
})();
