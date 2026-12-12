"""SIP / goal planning math (monthly compounding, end-of-month contributions)."""


def sip_projection(monthly, annual_return_pct, years, initial=0.0):
    months = int(round(years * 12))
    rm = (1 + annual_return_pct / 100) ** (1 / 12) - 1
    value = float(initial)
    yearly = [{"year": 0, "value": round(value, 2), "invested": round(float(initial), 2)}]
    for m in range(1, months + 1):
        value = value * (1 + rm) + monthly
        if m % 12 == 0:
            yearly.append({
                "year": m // 12, "value": round(value, 2),
                "invested": round(initial + monthly * m, 2),
            })
    invested = initial + monthly * months
    return {
        "monthly": monthly, "annual_return_pct": annual_return_pct,
        "years": years, "initial": initial,
        "future_value": round(value, 2),
        "total_invested": round(invested, 2),
        "growth": round(value - invested, 2),
        "yearly": yearly,
    }


def required_sip(target, annual_return_pct, years, initial=0.0):
    months = int(round(years * 12))
    rm = (1 + annual_return_pct / 100) ** (1 / 12) - 1
    future_needed = target - initial * (1 + rm) ** months
    if future_needed <= 0:
        monthly = 0.0
    elif abs(rm) < 1e-12:
        monthly = future_needed / months
    else:
        monthly = future_needed * rm / ((1 + rm) ** months - 1)
    monthly = max(0.0, monthly)
    projection = sip_projection(monthly, annual_return_pct, years, initial)
    return {"target": target, "required_monthly": round(monthly, 2), **projection}
