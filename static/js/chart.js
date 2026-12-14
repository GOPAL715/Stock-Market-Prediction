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

function _smaMinMax(seriesValues, smaLines) {
  const vals = [...seriesValues];
  (smaLines || []).forEach((l) => l.values.forEach((v) => { if (v != null) vals.push(v); }));
  return [Math.min(...vals), Math.max(...vals)];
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

function drawChart(canvas, series, onHover, forecast, smaLines, fan, markers, logScale) {
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  const values = series.map((p) => p.close);
  const fc = forecast && forecast.length ? forecast : [];
  const all = values.concat(fc);
  let [min, max] = _smaMinMax(all, smaLines);
  if (fan && fan.length) {
    min = Math.min(min, ...fan.map((f) => f.p10));
    max = Math.max(max, ...fan.map((f) => f.p90));
  }
  const span = max - min || 1;
  const x = (i) => PAD.l + (i / (all.length - 1)) * (W - PAD.l - PAD.r);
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
    const slotW = (W - PAD.l - PAD.r) / Math.max(1, all.length - 1);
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

  canvas.onmousemove = (e) => {
    const rect = canvas.getBoundingClientRect(), sx = (e.clientX - rect.left) * (W / rect.width);
    const i = Math.max(0, Math.min(values.length - 1,
      Math.round(((sx - PAD.l) / (W - PAD.l - PAD.r)) * (all.length - 1))));
    drawChart(canvas, series, onHover, fc, smaLines, fan, markers, useLog);
    ctx.beginPath(); ctx.arc(x(i), y(values[i]), 4, 0, Math.PI * 2);
    ctx.fillStyle = color; ctx.fill();
    onHover && onHover(series[i]);
  };
  canvas.onmouseleave = () => { drawChart(canvas, series, null, fc, smaLines, fan, markers, useLog); onHover && onHover(null); };
}

function drawCandles(canvas, series, onHover, smaLines, markers, logScale) {
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;
  const lows = series.map((p) => p.low), highs = series.map((p) => p.high);
  const [min, max] = _smaMinMax([...lows, ...highs], smaLines);
  const span = max - min || 1;
  const slot = (W - PAD.l - PAD.r) / series.length;
  const x = (i) => PAD.l + slot * (i + 0.5);
  const hasVol = series.some((p) => p.volume > 0);
  const volH = hasVol ? Math.round((H - PAD.t - PAD.b) * 0.16) : 0;
  const mainBottom = H - PAD.b - (hasVol ? volH + 8 : 0);
  const useLog = !!logScale && min > 0 && max > min;
  const y = useLog
    ? (v) => PAD.t + (1 - (Math.log10(Math.max(v, 1e-9)) - Math.log10(min))
        / (Math.log10(max) - Math.log10(min))) * (mainBottom - PAD.t)
    : (v) => PAD.t + (1 - (v - min) / span) * (mainBottom - PAD.t);
  const bodyW = Math.max(1, slot * 0.65);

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

  canvas.onmousemove = (e) => {
    const rect = canvas.getBoundingClientRect(), sx = (e.clientX - rect.left) * (W / rect.width);
    const i = Math.max(0, Math.min(series.length - 1, Math.floor((sx - PAD.l) / slot)));
    drawCandles(canvas, series, onHover, smaLines, markers, useLog);
    ctx.beginPath(); ctx.arc(x(i), y(series[i].close), 4, 0, Math.PI * 2);
    ctx.fillStyle = "#e6edf3"; ctx.fill();
    onHover && onHover(series[i]);
  };
  canvas.onmouseleave = () => { drawCandles(canvas, series, null, smaLines, markers, useLog); onHover && onHover(null); };
}
