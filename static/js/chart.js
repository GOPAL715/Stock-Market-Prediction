"use strict";
/** Minimal dependency-free line chart with hover crosshair.
 *  forecast: optional array of future prices drawn as a dashed extension. */
function drawChart(canvas, series, onHover, forecast) {
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height, pad = { l: 8, r: 64, t: 14, b: 26 };
  const values = series.map((p) => p.close);
  const fc = forecast && forecast.length ? forecast : [];
  const all = values.concat(fc);
  const min = Math.min(...all), max = Math.max(...all), span = max - min || 1;
  const x = (i) => pad.l + (i / (all.length - 1)) * (W - pad.l - pad.r);
  const y = (v) => pad.t + (1 - (v - min) / span) * (H - pad.t - pad.b);
  const up = values[values.length - 1] >= values[0];
  const color = up ? "#2ea043" : "#da3633";

  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  for (let i = 0; i <= 4; i++) {
    const v = min + (span * i) / 4, yy = y(v);
    ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(W - pad.r, yy); ctx.stroke();
    ctx.fillText(v.toFixed(2), W - pad.r + 8, yy + 4);
  }
  ctx.beginPath();
  values.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v))));
  ctx.lineTo(x(values.length - 1), H - pad.b); ctx.lineTo(x(0), H - pad.b); ctx.closePath();
  const grad = ctx.createLinearGradient(0, pad.t, 0, H - pad.b);
  grad.addColorStop(0, up ? "rgba(46,160,67,.35)" : "rgba(218,54,51,.35)");
  grad.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = grad; ctx.fill();
  ctx.beginPath();
  values.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v))));
  ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke();

  if (fc.length) {
    ctx.beginPath();
    ctx.moveTo(x(values.length - 1), y(values[values.length - 1]));
    fc.forEach((v, j) => ctx.lineTo(x(values.length + j), y(v)));
    ctx.strokeStyle = "#d29922"; ctx.lineWidth = 2; ctx.setLineDash([6, 5]); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#d29922"; ctx.font = "12px system-ui";
    ctx.fillText("forecast →", x(values.length) + 4, y(fc[fc.length - 1]) - 8);
  }

  canvas.onmousemove = (e) => {
    const rect = canvas.getBoundingClientRect(), sx = (e.clientX - rect.left) * (W / rect.width);
    const i = Math.max(0, Math.min(values.length - 1,
      Math.round(((sx - pad.l) / (W - pad.l - pad.r)) * (all.length - 1))));
    drawChart(canvas, series, onHover, fc); // redraw clean
    ctx.beginPath(); ctx.arc(x(i), y(values[i]), 4, 0, Math.PI * 2);
    ctx.fillStyle = color; ctx.fill();
    onHover && onHover(series[i]);
  };
  canvas.onmouseleave = () => { drawChart(canvas, series, null, fc); onHover && onHover(null); };
}
