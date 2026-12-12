"use strict";
/* Header global search: exact symbol jumps to its page, anything else
   goes to the Market page search (?q=). */
(function () {
  const form = document.querySelector("#globalSearchForm");
  const input = document.querySelector("#globalSearch");
  if (!form || !input) return;
  const known = new Set();
  fetch("/api/stocks").then((r) => (r.ok ? r.json() : [])).then((rows) => {
    if (!Array.isArray(rows)) return;
    const dl = document.querySelector("#globalSymbols");
    dl.innerHTML = rows.map((r) => {
      known.add(r.symbol);
      return `<option value="${r.symbol}">${r.name} (${r.country === "IN" ? "India" : "US"})</option>`;
    }).join("");
  }).catch(() => {});
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = (input.value || "").trim().toUpperCase();
    if (!val) return;
    location.href = known.has(val) ? `/stock/${val}` : `/?q=${encodeURIComponent(val)}`;
  });
})();
