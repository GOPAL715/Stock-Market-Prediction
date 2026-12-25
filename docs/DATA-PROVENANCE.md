# Market-data provenance contract

Quote, history, and options responses now include a `provenance` object. It
contains `source`, `source_timestamp`, `received_at`, `freshness_state`,
`age_seconds`, and `stale_after_seconds`.

`freshness_state` is one of:

- `live` — a provider reports a current feed;
- `delayed` — Yahoo or another delayed provider supplied the value;
- `eod` — an official end-of-day/bhavcopy value;
- `stale` — the source timestamp exceeded the configured threshold;
- `simulated` — deterministic offline/paper data;
- `unavailable` — no usable value or timestamp exists.

Existing response fields are preserved. Provider OHLCV rows are validated
before they can replace a quote or enter the price cache; malformed rows are
ignored and the last good value (or clearly labelled simulation) remains.

The default stale threshold is 86,400 seconds. A deployment may override the
legacy data-quality threshold with `STOCK_STALE_PRICE_HOURS`; clients should
always use `freshness_state` rather than infer freshness from a clock alone.
