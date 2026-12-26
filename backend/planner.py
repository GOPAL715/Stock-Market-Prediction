"""SIP / goal planning math (monthly compounding, end-of-month contributions)."""


def sip_projection(monthly, annual_return_pct, years, initial=0.0, step_up_pct=0.0):
    months = int(round(years * 12))
    rm = (1 + annual_return_pct / 100) ** (1 / 12) - 1
    value = float(initial)
    invested = float(initial)
    yearly = [{"year": 0, "value": round(value, 2), "invested": round(float(initial), 2)}]
    for m in range(1, months + 1):
        contrib = monthly * (1 + step_up_pct / 100) ** ((m - 1) // 12)
        value = value * (1 + rm) + contrib
        invested += contrib
        if m % 12 == 0:
            yearly.append({
                "year": m // 12, "value": round(value, 2),
                "invested": round(invested, 2),
            })
    return {
        "monthly": monthly, "annual_return_pct": annual_return_pct,
        "years": years, "initial": initial, "step_up_pct": step_up_pct,
        "future_value": round(value, 2),
        "total_invested": round(invested, 2),
        "growth": round(value - invested, 2),
        "yearly": yearly,
    }


def required_sip(target, annual_return_pct, years, initial=0.0,
                 step_up_pct=0.0, inflation_pct=0.0):
    months = int(round(years * 12))
    rm = (1 + annual_return_pct / 100) ** (1 / 12) - 1
    nominal_target = target * (1 + inflation_pct / 100) ** years
    future_needed = nominal_target - initial * (1 + rm) ** months
    if future_needed <= 0:
        monthly = 0.0
    else:
        # FV factor of a unit monthly contribution with annual step-ups.
        factor = sum((1 + step_up_pct / 100) ** ((m - 1) // 12) * (1 + rm) ** (months - m)
                     for m in range(1, months + 1))
        monthly = future_needed / factor if factor > 0 else 0.0
    monthly = max(0.0, monthly)
    projection = sip_projection(monthly, annual_return_pct, years, initial,
                                step_up_pct=step_up_pct)
    return {"target": target, "nominal_target": round(nominal_target, 2),
            "inflation_pct": inflation_pct,
            "required_monthly": round(monthly, 2), **projection}

