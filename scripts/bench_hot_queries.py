"""Benchmark hot API queries and print cProfile hotspots.

The benchmark uses the simulated market and a fixed six-symbol sample by
default, so it is deterministic, offline, and bounded enough for local runs.
Pass ``--full-universe`` to exercise the complete simulated universe. The
positional iteration argument is retained for compatibility with the original
``/api/stocks`` benchmark.

Usage:
    python scripts/bench_hot_queries.py [iterations]
    python scripts/bench_hot_queries.py 5 --full-universe
"""
import argparse
import cProfile
import io
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app_runtime import create_app  # noqa: E402
from market import MarketEngine  # noqa: E402

DEFAULT_SYMBOLS = ("AAPL", "MSFT", "NVDA", "RELIANCE", "TCS", "BTCUSD")
ENDPOINTS = (
    ("stocks", "/api/stocks?market=ALL"),
    ("screener", "/api/screener?market=ALL"),
    ("digest", "/api/digest?horizon=30"),
    ("prediction", "/api/stocks/AAPL/prediction?horizon=30"),
)


def pct(values, percentile):
    """Return a nearest-rank percentile from a non-empty sequence."""
    ordered = sorted(values)
    index = min(
        len(ordered) - 1,
        int(round((percentile / 100.0) * (len(ordered) - 1))),
    )
    return ordered[index]


def _parse_symbols(value):
    symbols = tuple(dict.fromkeys(
        part.strip().upper() for part in value.split(",") if part.strip()))
    if not symbols:
        raise ValueError("--symbols must contain at least one symbol")
    return symbols


def _build_app(symbols):
    """Create an offline app and optionally constrain its market universe."""
    tmp = tempfile.TemporaryDirectory()
    engine = MarketEngine(mode="simulated")
    if symbols is not None:
        selected = tuple(symbols)

        def list_all(query="", sort="change_pct", order="desc",
                     market="ALL"):
            query = (query or "").strip().upper()
            market = (market or "ALL").strip().upper()
            rows = []
            for symbol in selected:
                row = engine.get(symbol)
                if row is None:
                    continue
                if query and query not in row["symbol"] and query not in row["name"].upper():
                    continue
                if market != "ALL" and row["market"] != market:
                    continue
                rows.append(row)
            reverse = order != "asc"
            key = sort if sort in {"change_pct", "change", "price", "name",
                                  "symbol", "volume"} else "change_pct"
            rows.sort(key=lambda row: row[key], reverse=reverse)
            return rows

        engine.list_all = list_all
        engine.symbols = lambda: list(selected)
    app = create_app(
        db_path=str(Path(tmp.name) / "benchmark.db"),
        market=engine,
        market_mode="simulated",
        start_live=False,
        auth_required=False,
    )
    app.config["TESTING"] = True
    return tmp, app


def _request(client, path):
    response = client.get(path)
    if response.status_code != 200:
        detail = response.get_data(as_text=True)[:240]
        raise RuntimeError(f"{path} returned {response.status_code}: {detail}")
    return response


def _timed(client, path, iterations):
    values = []
    payload_size = 0
    for _ in range(iterations):
        started = time.perf_counter()
        response = _request(client, path)
        values.append((time.perf_counter() - started) * 1000)
        payload_size = len(response.get_data())
    return values, payload_size


def _profile(client, path, limit):
    profile = cProfile.Profile()
    profile.enable()
    _request(client, path)
    profile.disable()
    output = io.StringIO()
    import pstats

    pstats.Stats(profile, stream=output).strip_dirs().sort_stats(
        "cumulative").print_stats(limit)
    return output.getvalue().strip()


def main(iterations=5, symbols=DEFAULT_SYMBOLS, profile_limit=12):
    if iterations < 1:
        raise ValueError("iterations must be at least 1")
    tmp, app = _build_app(symbols)
    try:
        client = app.test_client()
        print(
            f"mode=simulated symbols={len(symbols) if symbols else 'full'} "
            f"iterations={iterations}"
        )
        for name, path in ENDPOINTS:
            values, payload_size = _timed(client, path, iterations)
            print(
                f"{name:10s} p50={statistics.median(values):.3f}ms "
                f"p95={pct(values, 95):.3f}ms max={max(values):.3f}ms "
                f"payload={payload_size}B"
            )

        print("\ncProfile cumulative hotspots (one cold request each):")
        for name, path in ENDPOINTS:
            profile_tmp, profile_app = _build_app(symbols)
            try:
                print(f"\n[{name}] {path} (cold request)")
                print(_profile(profile_app.test_client(), path, profile_limit))
            finally:
                profile_tmp.cleanup()
    finally:
        tmp.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iterations", nargs="?", type=int, default=5)
    parser.add_argument(
        "--symbols", default=",".join(DEFAULT_SYMBOLS),
        help="comma-separated simulated symbols used for a bounded run",
    )
    parser.add_argument(
        "--full-universe", action="store_true",
        help="benchmark the complete simulated market instead of the sample",
    )
    parser.add_argument("--profile-limit", type=int, default=12)
    args = parser.parse_args()
    try:
        symbols = None if args.full_universe else _parse_symbols(args.symbols)
        main(args.iterations, symbols, args.profile_limit)
    except (RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
