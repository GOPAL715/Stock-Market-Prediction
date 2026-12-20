// Client-side i18n + display-currency selector (6.4). Strings come from the
// server catalogue (English fallback on the server); no build step required.
(async function () {
  let data;
  try {
    const res = await fetch("/api/i18n");
    if (!res.ok) return;
    data = await res.json();
  } catch { return; }

  function apply(strings) {
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const text = strings[el.dataset.i18n];
      if (text) el.textContent = text;
    });
  }
  apply(data.strings);

  const localeSel = document.querySelector("#localeSelect");
  const currencySel = document.querySelector("#currencySelect");
  if (localeSel) localeSel.value = data.locale;
  if (currencySel) currencySel.value = data.currency;

  async function save(key, value) {
    await fetch("/api/account/settings", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [key]: value }),
    });
    const res = await fetch("/api/i18n");
    if (res.ok) { data = await res.json(); apply(data.strings); }
  }
  localeSel?.addEventListener("change", (e) => save("locale", e.target.value));
  currencySel?.addEventListener("change", (e) => save("display_currency", e.target.value));
})();
