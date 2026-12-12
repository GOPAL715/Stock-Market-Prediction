"use strict";
/* Theme: applies the saved theme before body render (loaded in <head>),
   wires the toggle button on DOMContentLoaded. */
(function () {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  try {
    if (localStorage.getItem("theme") === "light") {
      document.documentElement.dataset.theme = "light";
    }
  } catch (e) { /* storage unavailable: stay dark */ }
  document.addEventListener("DOMContentLoaded", () => {
    const btn = document.querySelector("#themeToggle");
    if (!btn) return;
    const sync = () => {
      btn.textContent = document.documentElement.dataset.theme === "light"
        ? "Dark mode" : "Light mode";
    };
    sync();
    btn.addEventListener("click", () => {
      const light = document.documentElement.dataset.theme !== "light";
      if (light) document.documentElement.dataset.theme = "light";
      else delete document.documentElement.dataset.theme;
      try { localStorage.setItem("theme", light ? "light" : "dark"); } catch (e) {}
      sync();
    });
  });
})();
