"use strict";
let current = null;

function color(v) {
  if (v === null || v === undefined) return "#2a343f";
  if (v >= 0) return `rgba(46,160,67,${(0.15 + 0.8 * v).toFixed(2)})`;
  return `rgba(218,54,51,${(0.15 + 0.8 * -v).toFixed(2)})`;
}

function draw(d) {
  current = d;
  const canvas = document.querySelector("#corrChart");
  const ctx = canvas.getContext("2d");
  const n = d.symbols.length;
  const left = 64, top = 64, plot = Math.min(canvas.width - left - 16, canvas.height - top - 16);
  const cell = plot / n;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.font = "10px system-ui";
  d.matrix.forEach((row, i) => {
    row.forEach((v, j) => {
      ctx.fillStyle = color(v);
      ctx.fillRect(left + j * cell, top + i * cell, Math.max(1, cell - 1), Math.max(1, cell - 1));
    });
  });
  ctx.fillStyle = "#8b98a5";
  d.symbols.forEach((s, i) => {
    ctx.save();
    ctx.translate(left + i * cell + cell / 2, top - 6);
    ctx.rotate(-Math.PI / 4);
    ctx.textAlign = "left";
    ctx.fillText(s, 0, 0);
    ctx.restore();
    ctx.textAlign = "right";
    ctx.fillText(s, left - 6, top + i * cell + cell / 2 + 3);
  });
  canvas.onmousemove = (e) => {
    const rect = canvas.getBoundingClientRect();
    const sx = (e.clientX - rect.left) * (canvas.width / rect.width);
    const sy = (e.clientY - rect.top) * (canvas.height / rect.height);
    const j = Math.floor((sx - left) / cell), i = Math.floor((sy - top) / cell);
    const tip = document.querySelector("#tooltip");
    if (i < 0 || j < 0 || i >= n || j >= n) { tip.textContent = ""; return; }
    const v = d.matrix[i][j];
    tip.textContent = `${d.symbols[i]} × ${d.symbols[j]}: ${v === null ? "—" : v.toFixed(2)}`;
  };
}

async function load() {
  const m = document.querySelector("#marketFilter").value;
  const lb = document.querySelector("#lookbackSelect").value;
  const d = await (await fetch(`/api/correlations?market=${m}&lookback=${lb}`)).json();
  if (d.error) { document.querySelector("#tooltip").textContent = d.error; return; }
  draw(d);
}
document.querySelector("#marketFilter").addEventListener("change", load);
document.querySelector("#lookbackSelect").addEventListener("change", load);
load();
