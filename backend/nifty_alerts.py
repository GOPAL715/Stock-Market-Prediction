"""Multi-condition alert evaluator with deduplication and stale-data guards (#193)."""


def evaluate_multi_condition_alert(
    alert_id: str,
    conditions: list[dict],
    snapshot: dict,
    *,
    dedupe_keys: set[str] | None = None,
) -> dict:
    """Evaluate a list of AND-combined conditions against a market snapshot.

    Each condition: {"field": str, "op": "gt"|"lt"|"gte"|"lte"|"eq", "value": float}
    """
    source = snapshot.get("source", "unknown")
    source_ts = snapshot.get("source_ts", "")
    if snapshot.get("is_stale"):
        return {
            "alert_id": alert_id,
            "outcome": "STALE_DATA",
            "matched_conditions": [],
            "source": source,
            "source_ts": source_ts,
        }

    matched = []
    for cond in conditions:
        field = cond["field"]
        op = cond["op"]
        target = cond["value"]
        actual = snapshot.get(field)
        if actual is None:
            return {
                "alert_id": alert_id,
                "outcome": "NOT_TRIGGERED",
                "matched_conditions": [],
                "source": source,
                "source_ts": source_ts,
            }
        ok = (
            (op == "gt" and actual > target)
            or (op == "gte" and actual >= target)
            or (op == "lt" and actual < target)
            or (op == "lte" and actual <= target)
            or (op == "eq" and actual == target)
        )
        if not ok:
            return {
                "alert_id": alert_id,
                "outcome": "NOT_TRIGGERED",
                "matched_conditions": [],
                "source": source,
                "source_ts": source_ts,
            }
        matched.append({"field": field, "actual": actual, "op": op, "target": target})

    dedupe_key = f"{alert_id}:{source_ts}"
    if dedupe_keys is not None:
        if dedupe_key in dedupe_keys:
            return {
                "alert_id": alert_id,
                "outcome": "DEDUPED",
                "matched_conditions": matched,
                "source": source,
                "source_ts": source_ts,
            }
        dedupe_keys.add(dedupe_key)

    return {
        "alert_id": alert_id,
        "outcome": "TRIGGERED",
        "matched_conditions": matched,
        "source": source,
        "source_ts": source_ts,
    }

