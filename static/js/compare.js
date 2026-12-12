"use strict";
const COLORS = ["#388bfd", "#2ea043", "#d29922", "#da3633", "#8957e5", "#39c5cf"];
const sign = (n) => (n >= 0 ? "+" : "") + Number(n).toFixed(2);

function draw(canvas, d) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const all = Object.values(d.series).flat();
  const min = Math.min(...all, 100), max = Math.max(...all, 100), span = max - min || 1;
  const X = (i) => 8 + (i / (d.dates.length - 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - min) / span) * (H - 30);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  for (let g = 0; g <= 4; g++) {
    const v = min + (span * g) / 4;
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v.toFixed(0), W - 56, Y(v) + 4);
  }
  ctx.strokeStyle = "#59636e";
  ctx.beginPath(); ctx.moveTo(8, Y(100)); ctx.lineTo(W - 64, Y(100)); ctx.stroke();
  d.symbols.forEach((sym, si) => {
    ctx.beginPath();
    d.series[sym].forEach((v, i) => (i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v))));
    ctx.strokeStyle = COLORS[si % COLORS.length];
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = COLORS[si % COLORS.length];
    ctx.fillText(sym, 12, 20 + si * 14);
  });
}

async function load() {
  const p = new URLSearchParams(new FormData(document.querySelector("#compareForm")));
  const msg = document.querySelector("#msg");
  const res = await fetch(`/api/compare?${p}`);
  const d = await res.json();
  if (!res.ok) { msg.textContent = d.error; return; }
  msg.textContent = "";
  draw(document.querySelector("#compareChart"), d);
  document.querySelector("#rows").innerHTML = d.symbols.map((s) =>
    `<tr><td><a href="/stock/${s}">${s}</a></td>
     <td class="${d.returns[s] >= 0 ? "up" : "down"}">${sign(d.returns[s])}%</td></tr>`).join("");
}
document.querySelector("#compareForm").addEventListener("submit", (e) => {
  e.preventDefault(); load();
});
load();
