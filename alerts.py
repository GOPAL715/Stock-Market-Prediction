"""Price-alert evaluation logic (pure functions, easily testable)."""

CONDITIONS = ("above", "below")


def condition_met(condition, price, target_price):
    """above: fires when price >= target; below: when price <= target."""
    if condition == "above":
        return price >= target_price
    if condition == "below":
        return price <= target_price
    raise ValueError(f"Unknown condition: {condition!r}")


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
    if alert.get("triggered_at"):
        status = "triggered"
    elif condition_met(alert["condition"], price, alert["target_price"]):
        status = "met"  # condition holds now; caller persists the trigger
    else:
        status = "watching"
    out.update({
        "current_price": price,
        "distance_pct": distance_pct(price, alert["target_price"]),
        "status": status,
        "currency": quote["currency"],
        "country": quote["country"],
        "name": quote["name"],
    })
    return out
