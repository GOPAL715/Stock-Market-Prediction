"""i18n catalogue, locale formatting and multi-currency reporting (6.4).

Only *reporting* aggregates are converted (never stored values). FX rates come
from a small TTL cache and fall back to documented static defaults when no
provider is configured. The translation layer always falls back to English and
never renders a raw key name.
"""
import time

DEFAULT_FX_TO_USD = {
    "USD": 1.0,
    "INR": 1.0 / 84.0,
    "EUR": 1.08,
    "JPY": 1.0 / 150.0,
    "CHF": 1.12,
    "SEK": 1.0 / 10.5,
    "NOK": 1.0 / 10.8,
}

SYMBOLS = {"USD": "$", "INR": "\u20b9", "EUR": "\u20ac", "JPY": "\u00a5",
           "CHF": "CHF ", "SEK": "kr ", "NOK": "kr "}

SUPPORTED_LOCALES = ("en", "hi", "es")
SUPPORTED_CURRENCIES = tuple(sorted(DEFAULT_FX_TO_USD))

# English is the source catalogue: every key must exist here.
TRANSLATIONS = {
    "en": {
        "portfolio.title": "Portfolio",
        "portfolio.holdings": "Holdings",
        "portfolio.share_links": "Share links",
        "portfolio.tax_report": "Realized capital gains",
        "common.loading": "Loading...",
        "common.currency": "Display currency",
        "common.language": "Language",
    },
    "hi": {
        "portfolio.title": "\u092a\u094b\u0930\u094d\u091f\u092b\u094b\u0932\u093f\u092f\u094b",
        "portfolio.holdings": "\u0939\u094b\u0932\u094d\u0921\u093f\u0902\u0917\u094d\u0938",
        "portfolio.share_links": "\u0936\u0947\u092f\u0930 \u0932\u093f\u0902\u0915",
        "portfolio.tax_report": "\u0935\u093e\u0938\u094d\u0924\u0935\u093f\u0915 \u092a\u0942\u0902\u091c\u0940\u0917\u0924 \u0932\u093e\u092d",
        "common.loading": "\u0932\u094b\u0921 \u0939\u094b \u0930\u0939\u093e \u0939\u0948...",
        "common.currency": "\u092a\u094d\u0930\u0926\u0930\u094d\u0936\u0928 \u092e\u0941\u0926\u094d\u0930\u093e",
        "common.language": "\u092d\u093e\u0937\u093e",
    },
    "es": {
        "portfolio.title": "Cartera",
        "portfolio.holdings": "Posiciones",
        "portfolio.share_links": "Enlaces compartidos",
        "portfolio.tax_report": "Ganancias de capital realizadas",
        "common.loading": "Cargando...",
        "common.currency": "Moneda de visualizaci\u00f3n",
        "common.language": "Idioma",
    },
}


def _humanize(key):
    return str(key).replace("_", " ").replace(".", " ").strip().title()


def translate(key, locale="en", **params):
    """Translate ``key``; English fallback and never a raw key name."""
    key = str(key)
    locale = str(locale or "en").lower()
    text = (TRANSLATIONS.get(locale) or {}).get(key)
    if text is None:
        text = TRANSLATIONS["en"].get(key)
    if text is None:
        text = _humanize(key)
    try:
        return text.format(**params) if params else text
    except (KeyError, IndexError, ValueError):
        return text


def catalogue(locale="en"):
    """English merged with the requested locale (missing keys fall back)."""
    merged = dict(TRANSLATIONS["en"])
    merged.update(TRANSLATIONS.get(str(locale or "en").lower()) or {})
    return merged


def convert_fx(amount, from_cur, to_cur, rates=None):
    r = rates or DEFAULT_FX_TO_USD
    f = str(from_cur).upper()
    t = str(to_cur).upper()
    if f not in r or t not in r:
        raise ValueError(f"Unsupported currency: {f} -> {t}")
    usd = float(amount) * r[f]
    return round(usd / r[t], 2)


def format_currency(amount, currency, locale="en"):
    c = str(currency).upper()
    try:
        return f"{SYMBOLS.get(c, c + ' ')}{float(amount):,.2f}"
    except (TypeError, ValueError):
        return f"{SYMBOLS.get(c, c + ' ')}--"


class FXRateCache:
    """TTL cache of {currency: rate_to_usd} with a static documented fallback."""

    def __init__(self, ttl_s=3600, provider=None):
        self.ttl_s = float(ttl_s)
        self.provider = provider
        self._rates, self._at = None, 0.0

    def rates(self, now=None):
        t = time.monotonic() if now is None else float(now)
        if self._rates is None or t - self._at > self.ttl_s:
            fresh = None
            if self.provider is not None:
                try:
                    fresh = self.provider()
                except Exception:
                    fresh = None
            self._rates = {**DEFAULT_FX_TO_USD, **(fresh or {})}
            self._at = t
        return self._rates

    def convert(self, amount, from_cur, to_cur, now=None):
        return convert_fx(amount, from_cur, to_cur, rates=self.rates(now))

