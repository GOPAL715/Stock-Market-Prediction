"use strict";
const fmtN = (n) => new Intl.NumberFormat("en", { maximumFractionDigits: 0 }).format(n);
const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;

function drawGrowth(canvas, yearly) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const vals = yearly.flatMap((p) => [p.value, p.invested]);
  const min = 0, max = Math.max(...vals) || 1;
  const X = (i) => 8 + (i / Math.max(1, yearly.length - 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - min) / (max - min || 1)) * (H - 30);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  for (let g = 0; g <= 4; g++) {
    const v = min + (max * g) / 4;
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(fmtN(v), W - 56, Y(v) + 4);
  }
  const line = (key, color, dashed) => {
    ctx.beginPath();
    yearly.forEach((p, i) => (i ? ctx.lineTo(X(i), Y(p[key])) : ctx.moveTo(X(i), Y(p[key]))));
    ctx.strokeStyle = color; ctx.lineWidth = 2;
    ctx.setLineDash(dashed ? [6, 5] : []); ctx.stroke(); ctx.setLineDash([]);
  };
  line("invested", "#8b98a5", true);
  line("value", "#2ea043", false);
}

async function runSip() {
  const p = new URLSearchParams(new FormData(document.querySelector("#sipForm")));
  const d = await (await fetch(`/api/planner/sip?${p}`)).json();
  const el = document.querySelector("#sipStats");
  if (d.error) { el.innerHTML = `<p class="down">${d.error}</p>`; return; }
  el.innerHTML = [
    card("Future value", fmtN(d.future_value)),
    card("Total invested", fmtN(d.total_invested)),
    card("Growth", fmtN(d.growth)),
  ].join("");
  drawGrowth(document.querySelector("#sipChart"), d.yearly);
}
async function runGoal() {
  const p = new URLSearchParams(new FormData(document.querySelector("#goalForm")));
  const d = await (await fetch(`/api/planner/goal?${p}`)).json();
  const el = document.querySelector("#goalStats");
  if (d.error) { el.innerHTML = `<p class="down">${d.error}</p>`; return; }
  el.innerHTML = [
    card("Required monthly", fmtN(d.required_monthly)),
    card("Target (today's money)", fmtN(d.target)),
    ...(d.nominal_target && Math.abs(d.nominal_target - d.target) > 0.5
      ? [card("Nominal target", fmtN(d.nominal_target))] : []),
    card("Projected", fmtN(d.future_value)),
    card("Total invested", fmtN(d.total_invested)),
  ].join("");
}
document.querySelector("#sipForm").addEventListener("submit", (e) => { e.preventDefault(); runSip(); });
document.querySelector("#goalForm").addEventListener("submit", (e) => { e.preventDefault(); runGoal(); });
runSip();
