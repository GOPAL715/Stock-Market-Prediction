"""i18n formatting and multi-currency FX conversion (6.4)."""

DEFAULT_FX_TO_USD = {
    "USD": 1.0,
    "INR": 1.0 / 84.0,
    "EUR": 1.08,
    "JPY": 1.0 / 150.0,
    "CHF": 1.12,
    "SEK": 1.0 / 10.5,
    "NOK": 1.0 / 10.8,
}

SYMBOLS = {"USD": "$", "INR": "₹", "EUR": "€", "JPY": "¥", "CHF": "CHF ", "SEK": "kr ", "NOK": "kr "}


def convert_fx(amount, from_cur, to_cur, rates=None):
    r = rates or DEFAULT_FX_TO_USD
    f = str(from_cur).upper()
    t = str(to_cur).upper()
    if f not in r or t not in r:
        raise ValueError(f"Unsupported currency: {f} -> {t}")
    usd = float(amount) * r[f]
    return round(usd / r[t], 2)


def format_currency(amount, currency):
    c = str(currency).upper()
    sym = SYMBOLS.get(c, f"{c} ")
    return f"{sym}{float(amount):,.2f}"
