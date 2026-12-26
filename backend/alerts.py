"""Price-alert evaluation logic (pure functions, easily testable)."""

CONDITIONS = ("above", "below", "trailing")


def condition_met(condition, price, target_price):
    """above: fires when price >= target; below: when price <= target.
    (trailing is evaluated against the tracked peak in the app layer.)"""
    if condition == "above":
        return price >= target_price
    if condition == "below":
        return price <= target_price
    raise ValueError(f"Unknown condition: {condition!r}")


def trailing_trigger_level(alert, price):
    peak = alert.get("peak_price") or price
    pct = alert.get("trailing_pct") or 0
    return peak * (1 - pct / 100)


def distance_pct(price, target_price):
    """How far the price sits from the target, as % of the target (+ above)."""
    return round((price - target_price) / target_price * 100, 2)


def enrich(alert, quote):
    """Alert dict + live status/price fields for API responses."""
    out = dict(alert)
    if quote is None:
        out.update(current_price=None, distance_pct=None, status="unknown",
                   currency=None, country=None, name=None)
        return out
    price = quote["price"]
    if alert["condition"] == "trailing":
        level = trailing_trigger_level(alert, price)
        met = price <= level
        dist = distance_pct(price, level) if level else 0.0
    else:
        met = condition_met(alert["condition"], price, alert["target_price"])
        dist = distance_pct(price, alert["target_price"])
    if alert.get("triggered_at"):
        status = "triggered"
    elif met:
        status = "met"  # condition holds now; caller persists the trigger
    else:
        status = "watching"
    out.update({
        "current_price": price,
        "distance_pct": dist,
        "status": status,
        "currency": quote["currency"],
        "country": quote["country"],
        "name": quote["name"],
    })
    return out


def mask_telegram_token(token):
    t = str(token or "")
    if not t:
        return ""
    return ("***" + t[-4:]) if len(t) > 4 else "***"


def send_telegram_message(bot_token, chat_id, text, transport=None):
    """Send a Telegram bot message with injectable transport; never raises."""
    import logging
    if not bot_token or not chat_id:
        return False, "bot_token and chat_id are required"
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {"chat_id": str(chat_id), "text": str(text)}
    try:
        if transport is not None:
            transport(url, payload)
        else:
            import requests
            resp = requests.post(url, json=payload, timeout=10)
            resp.raise_for_status()
        return True, None
    except Exception as exc:
        # Never log or return the bot token (it is part of the request URL).
        err = str(exc).replace(str(bot_token), mask_telegram_token(bot_token))
        logging.getLogger(__name__).warning("Telegram send failed: %s", err)
        return False, err

