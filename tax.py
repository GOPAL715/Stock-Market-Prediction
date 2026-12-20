"""Capital gains tax reporting for India (STCG/LTCG) and US-style summaries
(6.5 / issue #34).

Realized gains are computed with a FIFO lot engine over paper trades. India
uses the financial year (1 April - 31 March) and the 12-month holding split;
the US summary uses calendar years and short/long-term buckets plus a wash-sale
flag. Corporate actions are applied by the caller with the existing
``tracking._corp_adjusted_trades`` helper so already-adjusted bars are never
double-adjusted. This is an educational report, not tax advice.
"""
from datetime import date, datetime, timedelta

INDIA_STCG_MAX_DAYS = 365
US_LONG_TERM_DAYS = 365
WASH_SALE_WINDOW_DAYS = 30
DISCLAIMER = ("Educational summary only, not tax advice. Verify with a "
              "qualified professional; cost basis and corporate-action "
              "treatment may differ from your broker's records.")


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def india_financial_year(value, start_month=4):
    """Label ('2025-26') of the Indian FY containing ``value`` (Apr-Mar)."""
    d = _as_date(value)
    start = d.year if d.month >= start_month else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def fifo_lots(trades):
    """Match sells against buys FIFO (oldest first).

    ``trades``: [{symbol, side, qty, price, created_at?, id?}]. Returns
    {closed_lots: [...], open_lots: [...]} with per-lot P&L and holding days.
    """
    ordered = sorted(trades or [], key=lambda t: (
        str(t.get("created_at") or t.get("date") or t.get("executed_at") or ""),
        int(t.get("id") or 0)))
    queues, closed = {}, []
    for trade in ordered:
        sym = str(trade["symbol"]).upper()
        qty = abs(float(trade["qty"]))
        price = float(trade["price"])
        when = str(trade.get("created_at") or trade.get("date")
                   or trade.get("executed_at") or "")[:10]
        side = str(trade.get("side", "buy")).lower()
        book = queues.setdefault(sym, [])
        if side == "buy":
            book.append({"qty": qty, "price": price, "date": when})
            continue
        remaining = qty
        while remaining > 1e-9 and book:
            lot = book[0]
            take = min(lot["qty"], remaining)
            closed.append({
                "symbol": sym,
                "buy_date": lot["date"],
                "sell_date": when,
                "qty": round(take, 6),
                "buy_price": lot["price"],
                "sell_price": price,
                "pnl": round((price - lot["price"]) * take, 2),
                "holding_days": (_as_date(when) - _as_date(lot["date"])).days,
            })
            lot["qty"] -= take
            remaining -= take
            if lot["qty"] <= 1e-9:
                book.pop(0)
    open_lots = []
    for sym, book in queues.items():
        for lot in book:
            if lot["qty"] > 1e-9:
                open_lots.append({"symbol": sym, "qty": round(lot["qty"], 6),
                                  "price": lot["price"], "buy_date": lot["date"]})
    return {"closed_lots": closed, "open_lots": open_lots}


def _wash_sale_flags(closed_lots, trades):
    """Closed losses with a same-symbol buy within +/-30 days (US rule note)."""
    buys = {}
    for t in trades or []:
        if str(t.get("side", "buy")).lower() == "buy":
            d = str(t.get("created_at") or t.get("date") or "")[:10]
            if d:
                buys.setdefault(str(t["symbol"]).upper(), []).append(_as_date(d))
    flagged = []
    for lot in closed_lots:
        if lot["pnl"] >= 0:
            continue
        sell = _as_date(lot["sell_date"])
        window = [d for d in buys.get(lot["symbol"], [])
                  if abs((d - sell).days) <= WASH_SALE_WINDOW_DAYS]
        if window:
            flagged.append({**lot, "wash_sale_note":
                            "loss may be disallowed: repurchased within 30 days"})
    return flagged


def compute_capital_gains(lots, jurisdiction="IN"):
    """Classify closed lots into ST/LT buckets, grouped by period.

    India: financial year (Apr-Mar), LTCG when held > 365 days.
    US: calendar year, short-term <= 365 days, long-term > 365 days.
    """
    jurisdiction = str(jurisdiction).upper()
    if jurisdiction not in ("IN", "US"):
        raise ValueError("jurisdiction must be IN or US")
    buckets = {}
    term_key = "stcg" if jurisdiction == "IN" else "short_term"
    long_key = "ltcg" if jurisdiction == "IN" else "long_term"
    for lot in lots or []:
        sell = _as_date(lot["sell_date"])
        period = india_financial_year(sell) if jurisdiction == "IN" else str(sell.year)
        b = buckets.setdefault(period, {term_key: 0.0, long_key: 0.0})
        days = lot.get("holding_days")
        if days is None:
            days = (sell - _as_date(lot["buy_date"])).days
        pnl = lot.get("pnl")
        if pnl is None:
            pnl = ((float(lot["sell_price"]) - float(lot["buy_price"]))
                   * float(lot["qty"]))
        key = long_key if int(days) > 365 else term_key
        b[key] += float(pnl)
    for b in buckets.values():
        b[term_key] = round(b[term_key], 2)
        b[long_key] = round(b[long_key], 2)
        b["total_gain"] = round(b[term_key] + b[long_key], 2)
    total_short = round(sum(b[term_key] for b in buckets.values()), 2)
    total_long = round(sum(b[long_key] for b in buckets.values()), 2)
    return {
        "jurisdiction": jurisdiction,
        "stcg": total_short,
        "ltcg": total_long,
        "short_term": total_short,
        "long_term": total_long,
        "total_gain": round(total_short + total_long, 2),
        "period_label": ("financial year (Apr-Mar)" if jurisdiction == "IN"
                         else "calendar year"),
        "by_period": dict(sorted(buckets.items())),
        "note": ("India: STCG/LTCG on listed equity; dividends are taxed "
                 "separately and are not part of capital gains." if jurisdiction == "IN"
                 else "US-style summary: short/long-term buckets; wash-sale "
                      "losses may be disallowed."),
    }


def tax_report(trades, jurisdiction="IN", corp_actions=None):
    """FIFO-based realized-gains report for paper trades.

    ``corp_actions`` ({symbol: {splits, dividends}}) is applied with the
    existing tracking helper so splits/dividends are handled once.
    """
    adjusted, dividend_cash = list(trades or []), {}
    if corp_actions:
        from tracking import _corp_adjusted_trades
        adjusted, dividend_cash = _corp_adjusted_trades(trades, corp_actions)
    fifo = fifo_lots(adjusted)
    report = compute_capital_gains(fifo["closed_lots"], jurisdiction)
    report.update({
        "open_positions": fifo["open_lots"],
        "dividend_cash": {k: round(float(v), 2)
                          for k, v in (dividend_cash or {}).items()},
        "wash_sale_flagged": (_wash_sale_flags(fifo["closed_lots"], adjusted)
                              if str(jurisdiction).upper() == "US" else []),
        "disclaimer": DISCLAIMER,
    })
    return report
