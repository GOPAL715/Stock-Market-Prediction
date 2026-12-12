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

/* Keyboard shortcuts: "/" focus search, "g" then a letter = go to page,
   "t" toggle theme, "?" toggle this help. Ignored while typing. */
(function () {
  const GO = { d: "/digest", p: "/predictions", s: "/screener", a: "/alerts",
               n: "/notifications", h: "/", m: "/", c: "/correlations" };
  let gPending = false, gTimer = null, helpEl = null;

  function toggleHelp() {
    if (helpEl) { helpEl.remove(); helpEl = null; return; }
    helpEl = document.createElement("div");
    helpEl.className = "toast shortcut-help";
    helpEl.innerHTML =
      "<strong>Shortcuts</strong><br>/ — search a symbol<br>g then d/p/s/a/n/c/h — go to page" +
      "<br>t — toggle theme<br>? — this help<br>Esc — close";
    document.body.appendChild(helpEl);
  }

  document.addEventListener("keydown", (e) => {
    const tag = (e.target.tagName || "").toLowerCase();
    if (e.key === "Escape" && helpEl) { toggleHelp(); return; }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (["input", "select", "textarea"].includes(tag)) return;
    if (e.key === "/") {
      e.preventDefault();
      document.querySelector("#globalSearch")?.focus();
      return;
    }
    if (gPending) {
      gPending = false;
      clearTimeout(gTimer);
      const dest = GO[e.key.toLowerCase()];
      if (dest && location.pathname !== dest) location.href = dest;
      return;
    }
    if (e.key === "g") {
      gPending = true;
      gTimer = setTimeout(() => { gPending = false; }, 1000);
    } else if (e.key === "t") {
      document.querySelector("#themeToggle")?.click();
    } else if (e.key === "?") {
      toggleHelp();
    }
  });
})();
