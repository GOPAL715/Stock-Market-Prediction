"""Shared evaluation contract for every forecasting A/B experiment."""

def random_walk_baseline(base_price):
    return float(base_price)

def momentum_baseline(base_price, previous_price, lookback=1):
    base_price = float(base_price)
    previous_price = float(previous_price)
    if previous_price <= 0:
        return base_price
    return base_price * (base_price / previous_price) ** max(1, int(lookback))

def calibration_curve(probabilities, outcomes, bins=10):
    pairs = list(zip(probabilities, outcomes))
    out = []
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        bucket = [(float(p), bool(y)) for p, y in pairs
                  if lo <= p < hi or (i == bins - 1 and p == hi)]
        if bucket:
            out.append({"bin": i, "mean_probability": sum(p for p, _ in bucket) / len(bucket),
                        "frequency": sum(y for _, y in bucket) / len(bucket),
                        "count": len(bucket)})
    return out

def brier_score(probabilities, outcomes):
    pairs = list(zip(probabilities, outcomes))
    return (sum((float(p) - bool(y)) ** 2 for p, y in pairs) / len(pairs)
            if pairs else None)

def cost_adjusted_return(gross_return_pct, fee_pct=0.1, slippage_pct=0.05, trades=1):
    return float(gross_return_pct) - (float(fee_pct) + float(slippage_pct)) * int(trades)

def evaluation_contract():
    return {"baselines": ("random_walk", "momentum"), "calibration": "curve",
            "brier": True, "cost_aware": True, "keep_rule": "3/4 horizons and 2 points"}
