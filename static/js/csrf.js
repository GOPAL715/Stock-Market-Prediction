// CSRF double-submit: inject the session token into forms and same-origin
// fetch mutations. API-token clients send X-API-Key instead (exempt).
(function () {
  const meta = document.querySelector('meta[name="csrf-token"]');
  const token = meta && meta.content;
  if (!token) return;
  function addToken(form) {
    if (!form || form.querySelector('input[name="csrf_token"]')) return;
    const method = (form.method || "get").toLowerCase();
    if (!["post", "put", "patch", "delete"].includes(method)) return;
    const input = document.createElement("input");
    input.type = "hidden"; input.name = "csrf_token"; input.value = token;
    form.appendChild(input);
  }
  document.addEventListener("submit", (e) => {
    if (e.target && e.target.tagName === "FORM") addToken(e.target);
  }, true);
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("form").forEach(addToken);
  });
  const originalFetch = window.fetch;
  window.fetch = function (input, init) {
    const opts = init ? Object.assign({}, init) : {};
    const method = String(opts.method || (input && input.method) || "GET").toUpperCase();
    if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
      const headers = new Headers(opts.headers || (input && input.headers) || {});
      headers.set("X-CSRF-Token", token);
      opts.headers = headers;
    }
    return originalFetch(input, opts);
  };
})();
