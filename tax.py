"""Capital gains tax reporting for India (STCG/LTCG) and US-style summaries (6.5)."""
from datetime import date


def compute_capital_gains(lots, jurisdiction="IN"):
    """Compute STCG (<=365d) and LTCG (>365d) from closed lots."""
    stcg = ltcg = 0.0
    for lot in lots or []:
        buy_d = date.fromisoformat(str(lot["buy_date"])[:10])
        sell_d = date.fromisoformat(str(lot["sell_date"])[:10])
        days = (sell_d - buy_d).days
        pnl = (float(lot["sell_price"]) - float(lot["buy_price"])) * float(lot["qty"])
        if days > 365:
            ltcg += pnl
        else:
            stcg += pnl
    return {
        "jurisdiction": str(jurisdiction).upper(),
        "stcg": round(stcg, 2),
        "ltcg": round(ltcg, 2),
        "total_gain": round(stcg + ltcg, 2),
    }
