"use strict";
let all = [];
function render() {
  const q = (document.querySelector("#filter").value || "").toLowerCase();
  const rows = all.filter((e) => !q
    || `${e.group} ${e.method} ${e.path} ${e.description}`.toLowerCase().includes(q));
  document.querySelector("#count").textContent = `${rows.length} endpoints`;
  const groups = {};
  for (const e of rows) (groups[e.group] ||= []).push(e);
  document.querySelector("#docs").innerHTML = Object.entries(groups).map(([g, items]) => `
    <h2>${g}</h2>
    <table class="stocks"><thead><tr><th>Method</th><th>Path</th><th>Description</th></tr></thead>
    <tbody>${items.map((e) => `<tr><td>${e.method}</td><td>${e.path}</td><td>${e.description}</td></tr>`).join("")}</tbody></table>`
  ).join("") || "<p class='muted'>No endpoints match.</p>";
}
document.querySelector("#filter").addEventListener("input", render);
fetch("/api/docs.json").then((r) => r.json()).then((rows) => { all = rows; render(); });
