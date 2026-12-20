import tempfile
import unittest
from datetime import date, timedelta

import backtest
from app import create_app
from backtest import (
    bollinger_breakout,
    custom_strategy,
    custom_strategy_ohlc,
    eval_strategy_expr,
    macd_strategy,
    optimize_bollinger,
    optimize_macd,
    optimize_rsi,
    optimize_sma,
    rsi_mean_reversion,
    sma_crossover,
    walk_forward_sma,
)
from market import MarketEngine


def series(prices):
    start = date(2024, 1, 1)
    return [((start + timedelta(days=i)).isoformat(), float(p))
            for i, p in enumerate(prices)]


class TestSmaCrossover(unittest.TestCase):
    def test_uptrend_profits_and_trades_alternate(self):
        out = sma_crossover(series(range(100, 400)), fast=5, slow=20, fee_pct=0.1)
        self.assertGreater(out["final_value"], 150)
        self.assertEqual(out["trades"][0]["action"], "buy")
        actions = [t["action"] for t in out["trades"]]
        self.assertEqual(actions, ["buy"] + ["sell", "buy"] * ((len(actions) - 1) // 2)
                         if len(actions) % 2 else actions)
        for prev, cur in zip(actions, actions[1:]):
            self.assertNotEqual(prev, cur)

    def test_downtrend_stays_in_cash(self):
        out = sma_crossover(series(range(400, 100, -1)), fast=5, slow=20, fee_pct=0.1)
        self.assertEqual(out["n_trades"], 0)
        self.assertEqual(out["final_value"], 100.0)
        self.assertLess(out["buyhold_return_pct"], 0)

    def test_insufficient_history(self):
        with self.assertRaises(ValueError):
            sma_crossover(series(range(100, 130)), fast=20, slow=50)


class TestRsiMeanReversion(unittest.TestCase):
    def test_buys_oversold_sells_overbought(self):
        # 30 down bars (RSI pinned near 0), then 30 up bars (RSI near 100).
        prices = list(range(200, 170, -1)) + list(range(171, 201))
        out = rsi_mean_reversion(series(prices), period=14, fee_pct=0.1)
        self.assertEqual(out["strategy"], "rsi")
        self.assertEqual(out["period"], 14)
        actions = [t["action"] for t in out["trades"]]
        self.assertGreaterEqual(len(actions), 1)
        self.assertEqual(actions[0], "buy")  # first signal is oversold
        for prev, cur in zip(actions, actions[1:]):
            self.assertNotEqual(prev, cur)
        self.assertNotIn("fast", out)

    def test_validation_and_insufficient(self):
        with self.assertRaises(ValueError):
            rsi_mean_reversion(series(range(100, 114)), period=14)
        with self.assertRaises(ValueError):
            rsi_mean_reversion(series(range(100, 300)), oversold=70, overbought=30)


class TestMacd(unittest.TestCase):
    def test_uptrend_buys(self):
        # Accelerating series: MACD rises above its signal line. (A perfect
        # linear ramp holds MACD == signal forever and never crosses.)
        prices = [100 * (1.01 ** i) for i in range(150)]
        out = macd_strategy(series(prices), fast=12, slow=26, signal=9)
        self.assertEqual(out["strategy"], "macd")
        self.assertEqual(out["signal"], 9)
        actions = [t["action"] for t in out["trades"]]
        self.assertTrue(actions)
        self.assertEqual(actions[0], "buy")
        for prev, cur in zip(actions, actions[1:]):
            self.assertNotEqual(prev, cur)

    def test_validation_and_insufficient(self):
        with self.assertRaises(ValueError):
            macd_strategy(series(range(100, 400)), fast=26, slow=12)
        with self.assertRaises(ValueError):
            macd_strategy(series(range(100, 130)), fast=12, slow=26, signal=9)


class TestBollinger(unittest.TestCase):
    def test_breakout_buys(self):
        prices = [100.0] * 30 + [130.0] * 30
        out = bollinger_breakout(series(prices), period=20, mult=2.0)
        self.assertEqual(out["strategy"], "bollinger")
        actions = [t["action"] for t in out["trades"]]
        self.assertTrue(actions)
        self.assertEqual(actions[0], "buy")  # jump above upper band
        for prev, cur in zip(actions, actions[1:]):
            self.assertNotEqual(prev, cur)

    def test_validation_and_insufficient(self):
        with self.assertRaises(ValueError):
            bollinger_breakout(series(range(100, 400)), period=1)
        with self.assertRaises(ValueError):
            bollinger_breakout(series(range(100, 115)), period=20)


class TestOptimize(unittest.TestCase):
    def test_optimizer_ranks_and_splits(self):
        out = optimize_sma(series(range(100, 700)), fee_pct=0.1)
        self.assertGreater(out["evaluated"], 0)
        self.assertEqual(len(out["top"]), 5)
        trains = [r["train_return_pct"] for r in out["top"]]
        self.assertEqual(trains, sorted(trains, reverse=True))
        self.assertEqual(out["best_train"], out["top"][0])


class TestSlippage(unittest.TestCase):
    def test_slippage_reduces_returns_and_prices_fills(self):
        prices = series(range(100, 400))
        clean = sma_crossover(prices, fast=5, slow=20, fee_pct=0.1)
        slipped = sma_crossover(prices, fast=5, slow=20, fee_pct=0.1,
                                slippage_pct=0.5)
        self.assertEqual(clean["slippage_pct"], 0.0)
        self.assertEqual(slipped["slippage_pct"], 0.5)
        self.assertLess(slipped["final_value"], clean["final_value"])
        # Buy fills are marked up by the slippage percentage.
        buy_close = dict(prices)[slipped["trades"][0]["date"]]
        self.assertAlmostEqual(slipped["trades"][0]["price"],
                               buy_close * 1.005, places=1)
        with self.assertRaises(ValueError):
            sma_crossover(prices, fast=5, slow=20, slippage_pct=-1)


class TestTradeStats(unittest.TestCase):
    def test_closed_trade_win_stats(self):
        # Up leg then down leg: SMA buys early, sells after the peak.
        prices = series(list(range(100, 200)) + list(range(199, 120, -1)))
        out = sma_crossover(prices, fast=5, slow=20, fee_pct=0.1)
        self.assertGreaterEqual(out["closed_trades"], 1)
        self.assertIsNotNone(out["win_rate_pct"])
        self.assertTrue(0 <= out["win_rate_pct"] <= 100)
        if out["avg_win_pct"] is not None:
            self.assertGreater(out["avg_win_pct"], 0)
        if out["avg_loss_pct"] is not None:
            self.assertLess(out["avg_loss_pct"], 0)

    def test_no_closed_trades_on_monotonic_rise(self):
        out = sma_crossover(series(range(100, 400)), fast=5, slow=20)
        self.assertEqual(out["closed_trades"], 0)
        self.assertIsNone(out["win_rate_pct"])
        self.assertIsNone(out["avg_win_pct"])


class TestDrawdownDuration(unittest.TestCase):
    def test_peak_to_trough_bars(self):
        from backtest import _simulate

        prices = [100.0 + i for i in range(11)] + [105.0 - 5 * i for i in range(10)]
        dated = series(prices)
        out = _simulate(dated, lambda i, pos: "buy" if i == 0 else None,
                        start=0, fee_pct=0.0)
        self.assertEqual(out["max_dd_duration_bars"], 10)
        self.assertAlmostEqual(out["max_drawdown_pct"], (60 / 110 - 1) * 100, places=1)

    def test_exposure_pct(self):
        # Monotonic rise: SMA buys early and holds -> mostly exposed.
        out = sma_crossover(series(range(100, 400)), fast=5, slow=20, fee_pct=0.0)
        self.assertGreater(out["exposure_pct"], 90)
        # Monotonic fall: never buys -> zero exposure.
        out = sma_crossover(series(range(400, 100, -1)), fast=5, slow=20, fee_pct=0.0)
        self.assertEqual(out["exposure_pct"], 0.0)

    def test_cagr(self):
        long_run = sma_crossover(series(range(100, 1000)), fast=5, slow=20, fee_pct=0.0)
        self.assertIsNotNone(long_run["cagr_pct"])
        bars = 900 - 19
        expect = ((long_run["final_value"] / 100.0) ** (252 / bars) - 1) * 100
        self.assertAlmostEqual(long_run["cagr_pct"], expect, places=1)
        short = sma_crossover(series(range(100, 200)), fast=5, slow=20, fee_pct=0.0)
        self.assertIsNone(short["cagr_pct"])

    def test_sharpe_ratio(self):
        # Zigzag: equity returns vary -> finite Sharpe.
        prices = []
        v = 100.0
        for i in range(120):
            v *= 1.03 if i % 2 == 0 else 0.99
            prices.append(v)
        out = sma_crossover(series(prices), fast=5, slow=20, fee_pct=0.0)
        self.assertIsNotNone(out["sharpe_ratio"])
        # Steady +1%/day compounding beats the zigzag on risk-adjusted basis.
        steady = sma_crossover(series([100 * 1.01 ** i for i in range(120)]),
                               fast=5, slow=20, fee_pct=0.0)
        self.assertGreater(steady["sharpe_ratio"], out["sharpe_ratio"])
        # Too few bars (<20 returns) -> None.
        short = sma_crossover(series(range(100, 130)), fast=5, slow=20, fee_pct=0.0)
        self.assertIsNone(short["sharpe_ratio"])

    def test_sortino_ratio(self):
        from backtest import _simulate

        prices = []
        v = 100.0
        for i in range(120):
            v *= 1.03 if i % 2 == 0 else 0.99
            prices.append(v)
        # Buy-and-hold on an upward zigzag: positive mean, downside-only
        # deviation smaller than total deviation -> Sortino >= Sharpe.
        out = _simulate(series(prices), lambda i, pos: "buy" if i == 0 else None,
                        start=0, fee_pct=0.0)
        self.assertIsNotNone(out["sortino_ratio"])
        self.assertGreater(out["sharpe_ratio"], 0)
        self.assertGreaterEqual(out["sortino_ratio"], out["sharpe_ratio"])

    def test_no_drawdown_zero_duration(self):
        out = sma_crossover(series(range(100, 400)), fast=5, slow=20, fee_pct=0.0)
        self.assertEqual(out["max_dd_duration_bars"], 0)
        self.assertGreaterEqual(out["max_drawdown_pct"], -0.01)


class TestCustomStrategy(unittest.TestCase):
    def test_crossover_entry_exit(self):
        prices = series(list(range(100, 200)) + list(range(199, 120, -1)))
        out = custom_strategy(
            prices,
            "crossover(sma(close, 5), sma(close, 20))",
            "crossunder(sma(close, 5), sma(close, 20))",
            fee_pct=0.1)
        self.assertEqual(out["strategy"], "custom")
        actions = [t["action"] for t in out["trades"]]
        self.assertTrue(actions)
        self.assertEqual(actions[0], "buy")
        self.assertGreaterEqual(out["closed_trades"], 1)
        for prev, cur in zip(actions, actions[1:]):
            self.assertNotEqual(prev, cur)

    def test_rsi_entry_and_default_exit(self):
        prices = series(list(range(200, 140, -1)) + list(range(141, 220)))
        out = custom_strategy(prices, "rsi(close, 14) < 30", "", fee_pct=0.0)
        self.assertEqual(out["strategy"], "custom")
        self.assertIn("final_value", out)

    def test_short_selling_opens_and_covers(self):
        prices = series(list(range(200, 89, -1)) + list(range(91, 201)))
        long_only = custom_strategy(prices, "close > 150", "close < 120",
                                    fee_pct=0.0)
        shorted = custom_strategy(prices, "close > 150", "close < 120",
                                  fee_pct=0.0, allow_short=True)
        self.assertFalse(long_only["allow_short"])
        self.assertTrue(shorted["allow_short"])
        # Long-only never re-enters short after closing: sells pair with buys.
        acts_long = [t["action"] for t in long_only["trades"]]
        self.assertEqual(acts_long[0], "buy")
        self.assertGreaterEqual(shorted["closed_trades"],
                                long_only["closed_trades"] + 1)
        self.assertGreater(len(shorted["trades"]), len(long_only["trades"]))

    def test_pyramiding_adds_tranches(self):
        prices = series(range(100, 300))
        plain = custom_strategy(prices, "close > 100", "", fee_pct=0.0)
        pyramided = custom_strategy(prices, "close > 100", "", fee_pct=0.0,
                                    pyramiding=True)
        self.assertTrue(pyramided["pyramiding"])
        buys_plain = [t for t in plain["trades"] if t["action"] == "buy"]
        buys_pyr = [t for t in pyramided["trades"] if t["action"] == "buy"]
        self.assertEqual(len(buys_plain), 1)
        self.assertGreaterEqual(len(buys_pyr), 3)
        self.assertGreater(pyramided["final_value"], 100.0)

    def test_dsl_roc_stdev_delay(self):
        closes = [100.0, 110.0, 121.0, 133.1]
        roc = eval_strategy_expr("roc(close, 2)", {"close": closes})
        self.assertIsNone(roc[0])
        self.assertAlmostEqual(roc[2], 21.0, places=6)
        self.assertAlmostEqual(roc[3], 21.0, places=6)
        delayed = eval_strategy_expr("delay(close, 1)", {"close": closes})
        self.assertEqual(delayed, [None, 100.0, 110.0, 121.0])
        sd = eval_strategy_expr("stdev(close, 2)", {"close": [1.0, 2.0, 3.0]})
        self.assertAlmostEqual(sd[1], 0.5, places=9)
        self.assertAlmostEqual(sd[2], 0.5, places=9)
        # Usable inside strategies too.
        prices = series(range(100, 250))
        out = custom_strategy(prices, "roc(close, 5) > 2 AND close > delay(close, 5)",
                              "roc(close, 5) < 0", fee_pct=0.0)
        self.assertEqual(out["strategy"], "custom")

    def test_dsl_stoch_macd_atr(self):
        closes = [float(c) for c in range(100, 130)]
        fields = {"close": closes,
                  "high": [c + 1 for c in closes], "low": [c - 1 for c in closes],
                  "open": closes, "volume": [0.0] * len(closes)}
        stoch = eval_strategy_expr("stoch(14)", fields)
        self.assertIsNone(stoch[12])
        self.assertAlmostEqual(stoch[13], (113 - 99) / 15 * 100, places=4)
        macd = eval_strategy_expr("macd(close, 12, 26)",
                                  {"close": [float(c) for c in range(100, 200)]})
        self.assertIsNone(macd[24])
        self.assertGreater(macd[-1], 0)  # steady uptrend -> MACD positive
        atr = eval_strategy_expr("atr(close, 14)", fields)
        self.assertIsNone(atr[12])
        self.assertGreater(atr[-1], 0)
        # Usable in strategies.
        prices = series(range(100, 300))
        out = custom_strategy(prices, "stoch(14) > 80", "stoch(14) < 50",
                              fee_pct=0.0)
        self.assertEqual(out["strategy"], "custom")

    def test_script_mode(self):
        prices = series(list(range(100, 200)) + list(range(199, 120, -1)))
        script = ("fast = sma(close, 5)\nslow = sma(close, 20)\n"
                  "entry: crossover(fast, slow)\nexit: crossunder(fast, slow)")
        out = custom_strategy(prices, script, "", fee_pct=0.0)
        self.assertEqual(out["strategy"], "custom")
        self.assertGreaterEqual(out["closed_trades"], 1)
        # Single-line assignment form + semicolons.
        out2 = custom_strategy(prices, "x = sma(close, 5); entry: close > x; exit: close < x",
                               "", fee_pct=0.0)
        self.assertIn("final_value", out2)
        with self.assertRaises(ValueError):
            custom_strategy(prices, "fast = sma(close, 5)", "", fee_pct=0.0)

    def test_dsl_vwap(self):
        fields = {"close": [10.0, 20.0], "high": [10.0, 20.0],
                  "low": [10.0, 20.0], "open": [10.0, 20.0],
                  "volume": [1.0, 1.0]}
        out = eval_strategy_expr("vwap()", fields)
        self.assertAlmostEqual(out[0], 10.0)
        self.assertAlmostEqual(out[1], 15.0)
        # OHLC strategy with real volume (6-tuples) using vwap.
        rows = []
        prev = 100.0
        for c in range(100, 160):
            rows.append((prev, prev + 1, prev - 1, float(c), 1000.0))
            prev = float(c)
        bars = [(d,) + r for d, r in zip(
            [f"2024-01-{i + 1:02d}" for i in range(len(rows))], rows)]
        res = custom_strategy_ohlc(bars, "close > vwap()", "close < vwap()",
                                   fee_pct=0.0)
        self.assertEqual(res["strategy"], "custom")
        self.assertIn("final_value", res)

    def test_invalid_expressions_raise(self):
        prices = series(range(100, 200))
        for bad in ("", "bogus > 1", "sma(close, 0) > 1", "close >>", "foo(close) > 1"):
            with self.assertRaises(ValueError, msg=bad):
                custom_strategy(prices, bad, "", fee_pct=0.0)


def ohlc_bars(rows):
    """rows: [(open, high, low, close), ...] -> dated OHLC tuples."""
    start = date(2024, 1, 1)
    return [((start + timedelta(days=i)).isoformat(),) + tuple(float(x) for x in r)
            for i, r in enumerate(rows)]


class TestOhlcPrecision(unittest.TestCase):
    def test_next_open_execution(self):
        # closes 100..109, opens = prior close (first open 100)
        rows = []
        prev = 100.0
        for c in range(100, 110):
            rows.append((prev, prev + 1, prev - 1, float(c)))
            prev = float(c)
        bars = ohlc_bars(rows)
        out = custom_strategy_ohlc(bars, "close > 100", "close > 1000",
                                   fee_pct=0.0)
        self.assertEqual(out["execution"], "next_open")
        buys = [t for t in out["trades"] if t["action"] == "buy"]
        self.assertTrue(buys)
        # Signal at bar1 close (101) -> executes at bar2 open = 101.
        self.assertEqual(buys[0]["date"], bars[2][0])
        self.assertEqual(buys[0]["price"], bars[2][1])

    def test_stop_loss_and_take_profit(self):
        # Signal at bar1 close (100) -> entry at bar2 open (100). Bar2 low
        # 90 breaches the 5% stop (95) -> fill at the 95 stop level.
        rows = [(100, 101, 99, 99), (99, 101, 98, 100),
                (100, 106, 90, 104), (104, 105, 103, 104), (104, 105, 103, 104)]
        out = custom_strategy_ohlc(ohlc_bars(rows), "close >= 100",
                                   "close > 10000", fee_pct=0.0,
                                   stop_loss_pct=5.0)
        sl = [t for t in out["trades"] if t.get("reason") == "stop_loss"]
        self.assertTrue(sl)
        self.assertAlmostEqual(sl[0]["price"], 95.0, places=2)

        # TP: entry 100, bar2 high 112 >= 100*1.10 -> fill at 110.
        rows2 = [(100, 101, 99, 99), (99, 101, 98, 100),
                 (100, 112, 99, 111), (111, 112, 110, 111), (111, 112, 110, 111)]
        out2 = custom_strategy_ohlc(ohlc_bars(rows2), "close >= 100",
                                    "close > 10000", fee_pct=0.0,
                                    take_profit_pct=10.0)
        tp = [t for t in out2["trades"] if t.get("reason") == "take_profit"]
        self.assertTrue(tp)
        self.assertAlmostEqual(tp[0]["price"], 110.0, places=2)

    def test_trailing_stop_and_sl_priority(self):
        # Entry 100 at bar2 open; peak high 120 (bar3), then bar4 low 112
        # <= 120*0.95=114 -> trailing exit at 114.
        rows = [(100, 101, 99, 99), (99, 101, 98, 100),
                (100, 110, 99, 109), (109, 120, 108, 119),
                (119, 120, 112, 113), (113, 114, 112, 113)]
        out = custom_strategy_ohlc(ohlc_bars(rows), "close >= 100",
                                   "close > 10000", fee_pct=0.0,
                                   trailing_pct=5.0)
        ts = [t for t in out["trades"] if t.get("reason") == "trailing_stop"]
        self.assertTrue(ts)
        self.assertAlmostEqual(ts[0]["price"], 114.0, places=2)

        # Same bar breaches both SL (low 90) and TP (high 115): SL wins.
        rows2 = [(100, 101, 99, 99), (99, 101, 98, 100),
                 (100, 115, 90, 104), (104, 105, 103, 104), (104, 105, 103, 104)]
        out2 = custom_strategy_ohlc(ohlc_bars(rows2), "close >= 100",
                                    "close > 10000", fee_pct=0.0,
                                    stop_loss_pct=5.0, take_profit_pct=10.0)
        reasons = [t.get("reason") for t in out2["trades"]]
        self.assertIn("stop_loss", reasons)
        self.assertNotIn("take_profit", reasons)

    def test_gap_through_stop_fills_at_open(self):
        rows = [(100, 101, 99, 99), (99, 101, 98, 100),
                (100, 104, 99, 103), (90, 91, 89, 90), (90, 91, 89, 90)]
        out = custom_strategy_ohlc(ohlc_bars(rows), "close >= 100",
                                   "close > 10000", fee_pct=0.0,
                                   stop_loss_pct=5.0)
        sl = [t for t in out["trades"] if t.get("reason") == "stop_loss"]
        self.assertTrue(sl)
        self.assertEqual(sl[0]["price"], 90.0)  # gapped below the 95 stop

    def test_protective_validation(self):
        bars = ohlc_bars([(100, 101, 99, 100)] * 5)
        with self.assertRaises(ValueError):
            custom_strategy_ohlc(bars, "close > 0", "", fee_pct=0.0,
                                 stop_loss_pct=100.0)

    def test_limit_entry_fills_at_limit(self):
        # Signal bar1 close 100 -> 2% limit at 98 for bar2 only.
        # Bar2 opens 101, low 97 -> fills at the 98 limit, not the open.
        rows = [(100, 101, 99, 99), (99, 101, 98, 100),
                (101, 102, 97, 100), (100, 101, 99, 100), (100, 101, 99, 100)]
        out = custom_strategy_ohlc(ohlc_bars(rows), "close >= 100",
                                   "close > 10000", fee_pct=0.0,
                                   limit_entry_pct=2.0)
        self.assertEqual(out["limit_entry_pct"], 2.0)
        buys = [t for t in out["trades"] if t["action"] == "buy"]
        self.assertTrue(buys)
        self.assertEqual(buys[0]["price"], 98.0)

    def test_limit_entry_expires_when_not_reached(self):
        # Every next bar's low stays above the 2% limit -> never fills.
        rows = [(100, 101, 99, 99), (99, 101, 98, 100),
                (101, 103, 99, 102), (102, 103, 101, 102), (102, 103, 101, 102)]
        out = custom_strategy_ohlc(ohlc_bars(rows), "close >= 100",
                                   "close > 10000", fee_pct=0.0,
                                   limit_entry_pct=2.0)
        self.assertEqual([t for t in out["trades"] if t["action"] == "buy"], [])

    def test_commission_per_share(self):
        rows = []
        prev = 100.0
        for c in range(100, 160):
            rows.append((prev, prev + 1, prev - 1, float(c)))
            prev = float(c)
        bars = ohlc_bars(rows)
        plain = custom_strategy_ohlc(bars, "close > 100", "close > 10000",
                                     fee_pct=0.0)
        with_cps = custom_strategy_ohlc(bars, "close > 100", "close > 10000",
                                        fee_pct=0.0, commission_per_share=0.5)
        self.assertEqual(with_cps["commission_per_share"], 0.5)
        self.assertLess(with_cps["final_value"], plain["final_value"])
        with self.assertRaises(ValueError):
            custom_strategy_ohlc(bars, "close > 100", "", fee_pct=0.0,
                                 commission_per_share=-0.1)

    def test_walk_forward(self):
        out = walk_forward_sma(series(range(100, 700)), fee_pct=0.0, windows=3)
        self.assertGreaterEqual(out["evaluated"], 1)
        self.assertEqual(len(out["adaptive_windows"]), 3)
        self.assertEqual(out["windows_evaluated"], 3)
        for w in out["adaptive_windows"]:
            self.assertIn("chosen", w)
            self.assertIn("test_return_pct", w)
            self.assertLess(w["test_start_date"], w["test_end_date"] + "z")
        s = out["adaptive_summary"]
        self.assertTrue({"mean_test_return_pct", "median_test_return_pct",
                         "worst_test_return_pct", "positive_windows"} <= set(s))
        means = [r["mean_test_return_pct"] for r in out["fixed_top"]]
        self.assertEqual(means, sorted(means, reverse=True))
        with self.assertRaises(ValueError):
            walk_forward_sma(series(range(100, 150)), fee_pct=0.0, windows=5)

    def test_portfolio_ohlc_mode(self):
        from tracking import portfolio_backtest

        holdings = [{"symbol": "AAPL", "qty": 2, "currency": "USD"},
                    {"symbol": "MSFT", "qty": 1, "currency": "USD"}]
        out = portfolio_backtest(
            MarketEngine(), holdings, strategy="custom",
            entry_expr="close > sma(close, 5)", exit_expr="close < sma(close, 5)",
            fee_pct=0.0, exec_mode="open", stop_loss_pct=3.0)
        self.assertIn("USD", out["by_currency"])
        usd = out["by_currency"]["USD"]
        self.assertEqual(usd["execution"], "next_open")
        self.assertEqual(usd["stop_loss_pct"], 3.0)
        self.assertEqual(set(usd["holdings_run"]), {"AAPL", "MSFT"})
        self.assertGreater(len(usd["equity"]), 10)
        for t in usd["trades"]:
            self.assertIn(t["symbol"], {"AAPL", "MSFT"})

    def test_exec_open_endpoint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(),
                            start_live=False, auth_required=False).test_client()
        res = client.get("/api/stocks/AAPL/backtest?strategy=custom"
                         "&entry=close%20%3E%200&exec=open&sl=3&tp=8&trail=4")
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True)[:200])
        data = res.get_json()
        self.assertEqual(data["execution"], "next_open")
        self.assertEqual(data["stop_loss_pct"], 3.0)
        bad = client.get("/api/stocks/AAPL/backtest?strategy=custom"
                         "&entry=close%20%3E%200&exec=open&sl=100")
        self.assertEqual(bad.status_code, 400)
        # Limit + per-share commission params echo through.
        lim = client.get("/api/stocks/AAPL/backtest?strategy=custom"
                         "&entry=close%20%3E%200&exec=open&limit=2&cps=0.05").get_json()
        self.assertEqual(lim["limit_entry_pct"], 2.0)
        self.assertEqual(lim["commission_per_share"], 0.05)
        # Walk-forward endpoint.
        wf = client.get("/api/stocks/AAPL/backtest/walkforward"
                        "?strategy=sma&fee=0.1&windows=3")
        self.assertEqual(wf.status_code, 200, wf.get_data(as_text=True)[:200])
        wf_data = wf.get_json()
        self.assertEqual(len(wf_data["adaptive_windows"]), 3)
        self.assertIn("mean_test_return_pct", wf_data["adaptive_summary"])
        self.assertEqual(client.get(
            "/api/stocks/AAPL/backtest/walkforward?windows=99").status_code, 400)
        self.assertEqual(client.get(
            "/api/stocks/NOPE/backtest/walkforward").status_code, 404)


class TestStrategyOptimizers(unittest.TestCase):
    def test_rsi_macd_bollinger_grids(self):
        prices = series(range(100, 700))
        rsi = optimize_rsi(prices)
        self.assertEqual(rsi["evaluated"], 6)  # 3 periods x 2 oversold
        self.assertEqual(len(rsi["top"]), 5)
        self.assertIn("oversold", rsi["top"][0])
        macd = optimize_macd(prices)
        self.assertEqual(macd["evaluated"], 3)
        self.assertEqual(macd["top"][0]["signal"], 9)
        boll = optimize_bollinger(prices)
        self.assertEqual(boll["evaluated"], 9)  # 3 periods x 3 mults
        self.assertIn("mult", boll["top"][0])
        for out in (rsi, macd, boll):
            trains = [r["train_return_pct"] for r in out["top"]]
            self.assertEqual(trains, sorted(trains, reverse=True))
            self.assertEqual(out["best_train"], out["top"][0])


class TestOptimizerSharpeSort(unittest.TestCase):
    def test_rank_by_train_sharpe(self):
        prices = []
        v = 100.0
        for i in range(600):
            v *= 1.02 if i % 3 == 0 else 0.995 if i % 3 == 1 else 1.005
            prices.append(v)
        out = optimize_sma(series(prices), sort_by="sharpe")
        self.assertGreater(out["evaluated"], 0)
        sharpes = [r["train_sharpe"] for r in out["top"]
                   if r["train_sharpe"] is not None]
        self.assertEqual(sharpes, sorted(sharpes, reverse=True))
        self.assertIn("test_sharpe", out["top"][0])
        by_sortino = optimize_sma(series(prices), sort_by="sortino")
        sorts = [r["train_sortino"] for r in by_sortino["top"]
                 if r["train_sortino"] is not None]
        self.assertEqual(sorts, sorted(sorts, reverse=True))
        # Calmar keys exist per split (values may be None on short halves).
        by_calmar = optimize_sma(series(range(100, 1000)), sort_by="calmar")
        self.assertIn("train_calmar", by_calmar["top"][0])
        self.assertIn("full_calmar", by_calmar["top"][0])
        # Robust: ranked by min(train, test) return, descending.
        robust = optimize_sma(series(prices), sort_by="robust")
        mins = [min(r["train_return_pct"], r["test_return_pct"]) for r in robust["top"]]
        self.assertEqual(mins, sorted(mins, reverse=True))


class TestBacktestApi(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()

    def test_api_ok_and_validation(self):
        data = self.client.get("/api/stocks/AAPL/backtest?fast=10&slow=30").get_json()
        self.assertIn("final_value", data)
        self.assertGreater(len(data["equity"]), 10)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?fast=50&slow=20").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?fast=1&slow=20").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/backtest").status_code, 404)
        rsi = self.client.get("/api/stocks/AAPL/backtest?strategy=rsi").get_json()
        self.assertEqual(rsi["strategy"], "rsi")
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?strategy=rsi&period=1").status_code, 400)
        macd = self.client.get("/api/stocks/AAPL/backtest?strategy=macd").get_json()
        self.assertEqual(macd["strategy"], "macd")
        self.assertEqual((macd["fast"], macd["slow"], macd["signal"]), (12, 26, 9))
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?strategy=macd&fast=30&slow=12").status_code, 400)
        boll = self.client.get("/api/stocks/AAPL/backtest?strategy=bollinger").get_json()
        self.assertEqual(boll["strategy"], "bollinger")
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?strategy=bollinger&period=1").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?strategy=ichimoku").status_code, 400)
        import urllib.parse as _up
        cust = self.client.get(
            "/api/stocks/AAPL/backtest?strategy=custom&entry="
            + _up.quote("crossover(sma(close,5), sma(close,20))")
            + "&exit=" + _up.quote("crossunder(sma(close,5), sma(close,20))")).get_json()
        self.assertEqual(cust["strategy"], "custom")
        self.assertIn("final_value", cust)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?strategy=custom&entry=bogus > 1").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?strategy=custom").status_code, 400)
        slipped = self.client.get(
            "/api/stocks/AAPL/backtest?strategy=rsi&slippage=0.5").get_json()
        self.assertEqual(slipped["slippage_pct"], 0.5)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?slippage=abc").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest?slippage=9").status_code, 400)
        opt = self.client.get("/api/stocks/AAPL/backtest/optimize").get_json()
        self.assertGreater(opt["evaluated"], 0)
        self.assertIn("test_return_pct", opt["best_train"])
        for strat in ("rsi", "macd", "bollinger"):
            o = self.client.get(
                f"/api/stocks/AAPL/backtest/optimize?strategy={strat}").get_json()
            self.assertEqual(o["strategy"], strat)
            self.assertGreater(o["evaluated"], 0, strat)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest/optimize?strategy=nope").status_code, 400)
        by_sharpe = self.client.get(
            "/api/stocks/AAPL/backtest/optimize?strategy=rsi&sort=sharpe").get_json()
        self.assertEqual(by_sharpe["sort"], "sharpe")
        self.assertIn("train_sharpe", by_sharpe["top"][0])
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest/optimize?sort=alpha").status_code, 400)
        by_calmar = self.client.get(
            "/api/stocks/AAPL/backtest/optimize?sort=calmar").get_json()
        self.assertEqual(by_calmar["sort"], "calmar")
        self.assertIn("train_calmar", by_calmar["top"][0])
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/backtest/optimize").status_code, 404)


class TestIntradayBacktest(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()

    def test_intraday_endpoint(self):
        data = self.client.get(
            "/api/stocks/AAPL/backtest/intraday?interval=15m&days=3"
            "&strategy=sma&fast=5&slow=20").get_json()
        self.assertEqual(data["interval"], "15m")
        self.assertEqual(data["bars"], 78)  # 26 bars/day x 3 days (simulated)
        self.assertIn("final_value", data)
        self.assertEqual(data["strategy"], "sma")
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest/intraday?interval=3m").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/backtest/intraday?days=99").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/backtest/intraday").status_code, 404)
        # OHLC precision mode applies to intraday bars too (custom only).
        oh = self.client.get(
            "/api/stocks/AAPL/backtest/intraday?interval=15m&days=3"
            "&strategy=custom&entry=close%20%3E%20sma(close%2C5)&exec=open&sl=2").get_json()
        self.assertEqual(oh.get("execution"), "next_open")
        self.assertEqual(oh.get("stop_loss_pct"), 2.0)


class TestMonteCarlo(unittest.TestCase):
    def test_trade_shuffle_percentiles(self):
        import math as _math

        prices = series([100 + 10 * _math.sin(i / 3) for i in range(300)])
        out = custom_strategy(
            prices, "crossover(sma(close,5), sma(close,20))",
            "crossunder(sma(close,5), sma(close,20))", fee_pct=0.0)
        if out["closed_trades"] >= 5:
            self.assertIsNotNone(out["mc_final_p50"])
            self.assertLessEqual(out["mc_final_p5"], out["mc_final_p50"])
            self.assertLessEqual(out["mc_final_p50"], out["mc_final_p95"])
        else:
            self.assertIsNone(out["mc_final_p50"])


class TestPortfolioRebalance(unittest.TestCase):
    def test_rebalance_endpoint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        self.assertEqual(c.get(
            "/api/portfolio/rebalance-backtest?freq=weekly").status_code, 400)
        empty = c.get("/api/portfolio/rebalance-backtest").get_json()
        self.assertEqual(empty["by_currency"], {})
        c.post("/api/portfolio", json={"symbol": "AAPL", "qty": 2, "buy_price": 100})
        c.post("/api/portfolio", json={"symbol": "MSFT", "qty": 1, "buy_price": 100})
        d = c.get("/api/portfolio/rebalance-backtest?freq=quarterly").get_json()
        usd = d["by_currency"]["USD"]
        self.assertEqual(d["freq"], "quarterly")
        self.assertGreater(usd["n_rebalances"], 0)
        self.assertGreater(usd["final_value"], 0)
        self.assertIn("buyhold_return_pct", usd)


class TestPortfolioBacktest(unittest.TestCase):
    def test_portfolio_backtest_endpoint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        empty = c.get("/api/portfolio/backtest").get_json()
        self.assertEqual(empty["by_currency"], {})
        c.post("/api/portfolio", json={"symbol": "AAPL", "qty": 2, "buy_price": 100})
        c.post("/api/portfolio", json={"symbol": "MSFT", "qty": 1, "buy_price": 100})
        data = c.get("/api/portfolio/backtest?fast=10&slow=30").get_json()
        usd = data["by_currency"]["USD"]
        self.assertIn("final_value", usd)
        self.assertGreater(usd["current_value"], 0)
        self.assertEqual(c.get("/api/portfolio/backtest?fast=30&slow=10").status_code, 400)
        for strat in ("rsi", "macd", "bollinger"):
            d = c.get(f"/api/portfolio/backtest?strategy={strat}").get_json()
            self.assertEqual(d["strategy"], strat)
            self.assertIn("final_value", d["by_currency"]["USD"], strat)
        self.assertEqual(c.get("/api/portfolio/backtest?strategy=nope").status_code, 400)
        self.assertEqual(c.get("/api/portfolio/backtest?strategy=rsi&period=99").status_code, 400)


class TestPortfolioOptimize(unittest.TestCase):
    def test_optimizer_endpoint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        empty = c.get("/api/portfolio/backtest/optimize").get_json()
        self.assertEqual(empty["by_currency"], {})
        c.post("/api/portfolio", json={"symbol": "AAPL", "qty": 2, "buy_price": 100})
        c.post("/api/portfolio", json={"symbol": "MSFT", "qty": 1, "buy_price": 100})
        data = c.get("/api/portfolio/backtest/optimize").get_json()
        self.assertGreater(data["by_currency"]["USD"]["evaluated"], 0)
        self.assertEqual(c.get("/api/portfolio/backtest/optimize?fee=9").status_code, 400)
        d = c.get("/api/portfolio/backtest/optimize?strategy=bollinger").get_json()
        self.assertEqual(d["strategy"], "bollinger")
        self.assertGreater(d["by_currency"]["USD"]["evaluated"], 0)
        self.assertEqual(c.get("/api/portfolio/backtest/optimize?strategy=nope").status_code, 400)


    def test_save_list_delete_backtest(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()
        res = self.client.post("/api/stocks/AAPL/backtest/save",
                               json={"fast": 10, "slow": 30, "fee": 0.1})
        self.assertEqual(res.status_code, 201, res.get_json())
        row = res.get_json()
        self.assertEqual(row["symbol"], "AAPL")
        listed = self.client.get("/api/backtests").get_json()
        self.assertEqual(len(listed), 1)
        self.assertEqual(self.client.post("/api/stocks/AAPL/backtest/save",
                                          json={"fast": 50, "slow": 10}).status_code, 400)
        self.assertEqual(self.client.delete(
            f"/api/backtests/{row['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/backtests").get_json(), [])
        self.assertEqual(self.client.delete("/api/backtests/9999").status_code, 404)
        # Non-SMA strategies save too (period stored in fast, strategy tagged).
        res = self.client.post("/api/stocks/AAPL/backtest/save",
                               json={"strategy": "rsi", "period": 14, "fee": 0.1})
        self.assertEqual(res.status_code, 201, res.get_json())
        self.assertEqual(res.get_json()["strategy"], "rsi")
        self.assertEqual(res.get_json()["fast"], 14)
        self.assertIn("win_rate_pct", res.get_json())
        self.assertIn("closed_trades", res.get_json())
        for col in ("sharpe_ratio", "sortino_ratio", "cagr_pct",
                    "exposure_pct", "max_dd_duration_bars"):
            self.assertIn(col, res.get_json())
        res = self.client.post("/api/stocks/AAPL/backtest/save",
                               json={"strategy": "macd", "fee": 0.1})
        self.assertEqual(res.get_json()["strategy"], "macd")
        self.assertEqual((res.get_json()["fast"], res.get_json()["slow"]), (12, 26))
        self.assertEqual(self.client.post("/api/stocks/AAPL/backtest/save",
                                          json={"strategy": "nope"}).status_code, 400)
        listed = self.client.get("/api/backtests").get_json()
        self.assertEqual({r["strategy"] for r in listed}, {"rsi", "macd"})
        # Export/import round-trip.
        macd_id = res.get_json()["id"]
        exp = self.client.get(f"/api/backtests/{macd_id}/export").get_json()
        self.assertEqual((exp["strategy"], exp["fast"], exp["slow"]), ("macd", 12, 26))
        self.assertEqual(self.client.get(
            "/api/backtests/9999/export").status_code, 404)
        imp = self.client.post("/api/backtests/import", json={
            "symbol": "AAPL", "strategy": "sma", "fast": 10, "slow": 30, "fee": 0.1})
        self.assertEqual(imp.status_code, 201, imp.get_json())
        self.assertEqual(imp.get_json()["strategy"], "sma")
        self.assertEqual(self.client.post("/api/backtests/import", json={
            "symbol": "NOPE", "strategy": "sma"}).status_code, 404)


class ParameterisedStrategyTests(unittest.TestCase):
    def setUp(self):
        self.dated = [(f"2024-01-{i+1:02d}", 100.0 + (i % 15) * 1.5 + i * 0.2)
                      for i in range(120)]
        self.fields = {
            "close": [c for _, c in self.dated],
            "open": [c for _, c in self.dated],
            "high": [c + 1.0 for _, c in self.dated],
            "low": [c - 1.0 for _, c in self.dated],
            "volume": [1000.0] * len(self.dated),
        }

    def test_shorthand_indicators_and_defaults(self):
        self.assertEqual(
            backtest.eval_strategy_expr("sma(10)", self.fields),
            backtest.eval_strategy_expr("sma(close, 10)", self.fields),
        )
        self.assertEqual(
            backtest.eval_strategy_expr("ema(10)", self.fields),
            backtest.eval_strategy_expr("ema(close, 10)", self.fields),
        )
        self.assertEqual(
            backtest.eval_strategy_expr("rsi(14)", self.fields),
            backtest.eval_strategy_expr("rsi(close, 14)", self.fields),
        )
        self.assertEqual(
            backtest.eval_strategy_expr("atr(14)", self.fields),
            backtest.eval_strategy_expr("atr(close, 14)", self.fields),
        )
        # No-arg defaults
        self.assertEqual(
            backtest.eval_strategy_expr("sma()", self.fields),
            backtest.eval_strategy_expr("sma(close, 20)", self.fields),
        )

    def test_params_threading_and_validation(self):
        r1 = backtest.custom_strategy(
            self.dated, "sma(fast) > sma(slow)", "sma(fast) < sma(slow)",
            params={"fast": 5, "slow": 20},
        )
        r2 = backtest.custom_strategy(
            self.dated, "sma(5) > sma(20)", "sma(5) < sma(20)",
        )
        self.assertEqual(r1["total_return_pct"], r2["total_return_pct"])
        with self.assertRaises(ValueError):
            backtest.eval_strategy_expr("sma(fast) > 0", self.fields, params={"fast": "bad"})

    def test_walk_forward_custom_no_lookahead_and_oos_ranking(self):
        res = backtest.walk_forward_custom(
            self.dated,
            "sma(fast) > sma(slow)",
            "sma(fast) < sma(slow)",
            param_grid={"fast": [5, 10], "slow": [20, 30]},
            sort_by="return",
        )
        self.assertEqual(len(res["results"]), 4)
        oos_rets = [r["oos_return_pct"] for r in res["results"]]
        self.assertEqual(oos_rets, sorted(oos_rets, reverse=True))
        self.assertEqual(res["best_oos"], res["results"][0])

        # No-lookahead: mutating OOS half must not change train_return_pct
        mutated = list(self.dated)
        mid = len(mutated) // 2
        mutated[mid:] = [(d, c * 2.0) for d, c in mutated[mid:]]
        res_mut = backtest.walk_forward_custom(
            mutated,
            "sma(fast) > sma(slow)",
            "sma(fast) < sma(slow)",
            param_grid={"fast": [5, 10], "slow": [20, 30]},
        )
        by_p1 = {tuple(sorted(r["params"].items())): r["train_return_pct"] for r in res["results"]}
        by_p2 = {tuple(sorted(r["params"].items())): r["train_return_pct"] for r in res_mut["results"]}
        self.assertEqual(by_p1, by_p2)


class ShareableStrategyJsonTests(unittest.TestCase):
    def test_roundtrip_export_import_and_validation(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        client = app.test_client()
        ok = client.post("/api/backtest/AAPL/sweep", json={
            "entry": "sma(fast) > sma(slow)",
            "exit": "sma(fast) < sma(slow)",
            "param_grid": {"fast": [5, 10], "slow": [20, 30]},
        })
        self.assertEqual(ok.status_code, 200, ok.get_json())
        data = ok.get_json()
        self.assertIn("best_oos", data)
        self.assertEqual(len(data["results"]), 4)
        # Malformed/unknown params return 400
        bad = client.post("/api/backtest/AAPL/sweep", json={
            "entry": "sma(unknown_param) > 0",
            "param_grid": {"fast": [5]},
        })
        self.assertEqual(bad.status_code, 400)
        bad_grid = client.post("/api/backtest/AAPL/sweep", json={
            "entry": "sma(fast) > 0",
            "param_grid": {"fast": ["not_a_number"]},
        })
        self.assertEqual(bad_grid.status_code, 400)
        exp = client.post("/api/strategies/export", json={
            "name": "sma_cross",
            "entry": "sma(close, 5) > sma(close, 20)",
            "exit": "sma(close, 5) < sma(close, 20)",
            "params": {"fast": 5, "slow": 20},
            "config": {"fee_pct": 0.1},
        })
        self.assertEqual(exp.status_code, 200, exp.get_json())
        doc = exp.get_json()
        self.assertEqual(doc["schema_version"], "strategy-v1")

        imp = client.post("/api/strategies/import", json=doc)
        self.assertEqual(imp.status_code, 200, imp.get_json())
        self.assertEqual(imp.get_json(), doc)

        # Round-trip produces identical simulation results
        dated = [(f"2024-01-{i+1:02d}", 100.0 + (i % 10) * 1.5) for i in range(60)]
        r1 = backtest.custom_strategy(dated, doc["entry"], doc["exit"], fee_pct=doc["config"]["fee_pct"])
        r2 = backtest.custom_strategy(dated, imp.get_json()["entry"], imp.get_json()["exit"],
                                      fee_pct=imp.get_json()["config"]["fee_pct"])
        self.assertEqual(r1["total_return_pct"], r2["total_return_pct"])

        # Unknown / future schema_version rejected with 400
        bad = dict(doc, schema_version="strategy-v99")
        resp_bad = client.post("/api/strategies/import", json=bad)
        self.assertEqual(resp_bad.status_code, 400)
        self.assertIn("schema_version", resp_bad.get_json()["error"])


class ExecutionRealismTests(unittest.TestCase):
    def test_gap_through_stop_fills_at_open(self):
        # Bar 0: signal buy; Bar 1: open=100, close=100 (entry at 100);
        # Bar 2: open=80 (gaps below 95 stop), close=80 -> fills at 80 (-20%).
        ohlc = [
            ("2024-01-01", 100.0, 100.0, 100.0, 100.0),
            ("2024-01-02", 100.0, 101.0, 99.0, 100.0),
            ("2024-01-03", 80.0, 82.0, 79.0, 80.0),
            ("2024-01-04", 80.0, 81.0, 79.0, 80.0),
        ]
        def sig(i, in_pos):
            return "buy" if i == 0 else None
        res = backtest._simulate_ohlc(
            ohlc, sig, start=0, fee_pct=0.0, initial=100.0, stop_loss_pct=5.0
        )
        self.assertEqual(res["trades"][-1]["price"], 80.0)
        self.assertEqual(res["trades"][-1]["reason"], "stop_loss")
        self.assertAlmostEqual(res["total_return_pct"], -20.0, places=2)

    def test_bracket_oco_cancellation(self):
        ohlc = [
            ("2024-01-01", 100.0, 100.0, 100.0, 100.0),
            ("2024-01-02", 100.0, 102.0, 99.0, 100.0),
            ("2024-01-03", 100.0, 112.0, 99.0, 110.0),
            ("2024-01-04", 110.0, 110.0, 110.0, 110.0),
        ]
        def sig(i, in_pos):
            return "buy" if i == 0 else None
        res = backtest._simulate_ohlc(
            ohlc, sig, start=0, fee_pct=0.0, initial=100.0,
            stop_loss_pct=5.0, take_profit_pct=10.0,
        )
        self.assertEqual(res["oco_cancellations"], 1)
        self.assertEqual(res["trades"][-1]["reason"], "take_profit")
        self.assertAlmostEqual(res["total_return_pct"], 10.0, places=2)

    def test_short_borrow_accrual(self):
        # Short 1 share at 100 on bar 1, hold for 10 bars at 100 with 25.2% annual borrow
        # Daily borrow = 100 * (0.252 / 252) = 0.10 per bar -> 10 bars = 1.00
        ohlc = [(f"2024-01-{i+1:02d}", 100.0, 100.0, 100.0, 100.0) for i in range(11)]
        def sig(i, in_pos):
            return "sell" if i == 0 else None
        res = backtest._simulate_ohlc(
            ohlc, sig, start=0, fee_pct=0.0, initial=100.0,
            allow_short=True, borrow_rate_annual_pct=25.2,
        )
        self.assertAlmostEqual(res["borrow_cost"], 1.0, places=2)

    def test_margin_used_and_blocked(self):
        ohlc = [(f"2024-01-{i+1:02d}", 100.0, 100.0, 100.0, 100.0) for i in range(4)]
        def sig(i, in_pos):
            return "buy" if i == 0 else None
        res = backtest._simulate_ohlc(
            ohlc, sig, start=0, fee_pct=0.0, initial=100.0, margin_pct=50.0
        )
        self.assertAlmostEqual(res["margin_used"], 50.0, places=2)
        self.assertEqual(res["margin_blocked"], 0)


if __name__ == "__main__":
    unittest.main()
