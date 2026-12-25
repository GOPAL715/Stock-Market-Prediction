"use strict";

(function () {
  function showSection(sectionName) {
    const sections = document.querySelectorAll(".nifty-section");
    sections.forEach(function (el) {
      el.hidden = el.id !== "sec-" + sectionName;
    });
  }

  function renderPrediction(container, payload) {
    if (!container || !payload) return;
    container.textContent =
      (payload.classification || "NO_SIGNAL") +
      " | Score: " +
      String(payload.score ?? 0) +
      "/10 | Confidence: " +
      (payload.confidence || "LOW");
  }

  function initNiftyDashboard() {
    const nav = document.getElementById("nifty-nav");
    if (!nav) return;
    nav.addEventListener("click", function (ev) {
      const btn = ev.target.closest("button[data-section]");
      if (btn) {
        showSection(btn.getAttribute("data-section"));
      }
    });
  }

  if (typeof document !== "undefined") {
    document.addEventListener("DOMContentLoaded", initNiftyDashboard);
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = { showSection, renderPrediction };
  }
})();
