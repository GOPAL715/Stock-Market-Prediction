import unittest

from nifty_logic import NiftySignals, classify_regime, score_nifty_intraday


class TestNiftyLogic(unittest.TestCase):
    def test_bullish_trending_up_reference(self):
        sig = NiftySignals(
            spot_price=25850.0,
            ema_fast=25830.0,
            ema_slow=25790.0,
            rsi=62.0,
            atr_pct=0.6,
            higher_highs_lows=True,
            pcr_change=0.08,
            oi_bullish_score=2,
            structure_score=2,
        )
        res = score_nifty_intraday(sig)
        self.assertEqual(res["regime"], "TRENDING_UP")
        # ema(+2) + options(+2) + pcr(+1) + rsi(+2) + structure(+2) = +9
        self.assertEqual(res["score"], 9)
        self.assertEqual(res["classification"], "BULLISH")
        self.assertEqual(res["confidence"], "HIGH")

    def test_bearish_trending_down_reference(self):
        sig = NiftySignals(
            spot_price=25700.0,
            ema_fast=25740.0,
            ema_slow=25800.0,
            rsi=38.0,
            atr_pct=0.7,
            lower_highs_lows=True,
            pcr_change=-0.07,
            oi_bullish_score=-2,
            structure_score=-2,
        )
        res = score_nifty_intraday(sig)
        self.assertEqual(res["regime"], "TRENDING_DOWN")
        self.assertEqual(res["score"], -9)
        self.assertEqual(res["classification"], "BEARISH")
        self.assertEqual(res["confidence"], "HIGH")

    def test_sideways_regime(self):
        sig = NiftySignals(
            spot_price=25850.0,
            ema_fast=25855.0,
            ema_slow=25850.0,
            rsi=50.0,
            atr_pct=0.4,
            pcr_change=0.0,
            oi_bullish_score=0,
            structure_score=0,
        )
        res = score_nifty_intraday(sig)
        self.assertEqual(res["regime"], "SIDEWAYS")
        self.assertEqual(res["classification"], "SIDEWAYS")

    def test_invalid_data_returns_no_signal(self):
        sig = NiftySignals(
            spot_price=25850.0,
            ema_fast=25830.0,
            ema_slow=25790.0,
            rsi=62.0,
            atr_pct=0.6,
            data_valid=False,
        )
        self.assertEqual(classify_regime(sig), "UNCLEAR")
        res = score_nifty_intraday(sig)
        self.assertEqual(res["classification"], "NO_SIGNAL")


if __name__ == "__main__":
    unittest.main()
