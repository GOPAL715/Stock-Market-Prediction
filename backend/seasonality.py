"""Significance-gated seasonality and calendar effects (4.7 / issue #20).

These are *descriptive* statistics of past returns, not predictive signals.
Each calendar bucket (month-of-year or day-of-week) is tested with a
permutation test (fixed seed, reproducible): the observed mean return is
compared against the distribution of means obtained by shuffling the return
labels. Only effects that pass a Bonferroni-corrected significance gate AND
have a stable sign in both halves of the sample are surfaced.
"""
import calendar
import datetime
import math
import random

DEFAULT_PERMUTATIONS = 1000
DEFAULT_SEED = 20261220
DISCLAIMER = ("Descriptive statistics of past returns; not a forecast. "
              "Small samples and multiple testing can produce spurious effects.")


def daily_returns(dated_closes):
    """[(date_str, pct_return)] from [(date, close)]."""
    out = []
    for i in range(1, len(dated_closes)):
        d, c = dated_closes[i]
        prev = dated_closes[i - 1][1]
        try:
            prev = float(prev)
            c = float(c)
        except (TypeError, ValueError):
            continue
        if prev > 0 and math.isfinite(prev) and math.isfinite(c):
            out.append((str(d)[:10], (c / prev - 1.0) * 100.0))
    return out


def bucket_key(date_str, mode="month"):
    if mode == "month":
        return int(date_str[5:7])
    y, m, d = int(date_str[:4]), int(date_str[5:7]), int(date_str[8:10])
    return datetime.date(y, m, d).weekday()


def bucket_label(bucket, mode="month"):
    if mode == "month":
        return calendar.month_abbr[int(bucket)]
    return calendar.day_name[int(bucket)]


def _group_means(labels, values):
    sums, counts = {}, {}
    for b, v in zip(labels, values):
        sums[b] = sums.get(b, 0.0) + v
        counts[b] = counts.get(b, 0) + 1
    return {b: sums[b] / counts[b] for b in sums if counts[b]}, counts


def permutation_test(returns, mode="month", permutations=DEFAULT_PERMUTATIONS,
                     seed=DEFAULT_SEED):
    """Per-bucket permutation p-values (two-sided) for mean daily returns."""
    labels = [bucket_key(d, mode) for d, _ in returns]
    values = [r for _, r in returns]
    if not values:
        return []
    observed, counts = _group_means(labels, values)
    buckets = sorted(observed)
    hits = {b: 0 for b in buckets}
    rng = random.Random(seed)
    shuffled = list(values)
    for _ in range(int(permutations)):
        rng.shuffle(shuffled)
        means, _ = _group_means(labels, shuffled)
        for b in buckets:
            if abs(means[b]) >= abs(observed[b]) - 1e-12:
                hits[b] += 1
    n_tests = len(buckets)
    rows = []
    for b in buckets:
        p = (hits[b] + 1) / (permutations + 1)
        rows.append({
            "bucket": b,
            "label": bucket_label(b, mode),
            "mean_pct": round(observed[b], 4),
            "n": counts[b],
            "p_value": round(p, 4),
            "p_adjusted": round(min(1.0, p * n_tests), 4),
        })
    return rows


def _stability(returns, mode, rows):
    """Mark each bucket stable when both halves agree on the sign."""
    half = len(returns) // 2
    first_labels = [bucket_key(d, mode) for d, _ in returns[:half]]
    second_labels = [bucket_key(d, mode) for d, _ in returns[half:]]
    first, _ = _group_means(first_labels, [r for _, r in returns[:half]])
    second, _ = _group_means(second_labels, [r for _, r in returns[half:]])
    for row in rows:
        b = row["bucket"]
        m1, m2 = first.get(b), second.get(b)
        row["stable"] = bool(
            m1 is not None and m2 is not None and row["mean_pct"] != 0
            and math.copysign(1, m1) == math.copysign(1, m2)
            == math.copysign(1, row["mean_pct"]))
        row["first_half_mean_pct"] = round(m1, 4) if m1 is not None else None
        row["second_half_mean_pct"] = round(m2, 4) if m2 is not None else None
    return rows


def analyze_seasonality(dated_closes, modes=("month", "weekday"),
                        permutations=DEFAULT_PERMUTATIONS, seed=DEFAULT_SEED,
                        alpha=0.05, min_samples=10):
    """Significance + stability gated calendar effects.

    Returns {samples, start, end, disclaimer, modes: {mode: {rows,
    significant, bonferroni_alpha}}}. ``rows`` is the full audit trail;
    ``significant`` is the only surfaced list.
    """
    returns = daily_returns(dated_closes)
    out = {
        "samples": len(returns),
        "start": returns[0][0] if returns else None,
        "end": returns[-1][0] if returns else None,
        "disclaimer": DISCLAIMER,
        "modes": {},
    }
    for mode in modes:
        rows = permutation_test(returns, mode=mode,
                                permutations=permutations, seed=seed)
        rows = _stability(returns, mode, rows)
        significant = [r for r in rows
                       if r["p_adjusted"] <= alpha and r["stable"]
                       and r["n"] >= min_samples]
        out["modes"][mode] = {
            "rows": rows,
            "significant": significant,
            "bonferroni_alpha": round(alpha / len(rows), 5) if rows else None,
        }
    return out

