import unittest

from nifty_alerts import evaluate_multi_condition_alert


class TestNiftyAlerts(unittest.TestCase):
    def test_multi_condition_triggers_and_deduplicates(self):
        conds = [
            {"field": "spot_price", "op": "gt", "value": 25800.0},
            {"field": "rsi", "op": "gte", "value": 60.0},
            {"field": "pcr", "op": "gt", "value": 1.0},
        ]
        snap = {
            "spot_price": 25850.0,
            "rsi": 62.5,
            "pcr": 1.15,
            "source": "upstox",
            "source_ts": "2026-12-26T05:00:00Z",
            "is_stale": False,
        }
        seen = set()
        first = evaluate_multi_condition_alert("a1", conds, snap, dedupe_keys=seen)
        self.assertEqual(first["outcome"], "TRIGGERED")
        self.assertEqual(len(first["matched_conditions"]), 3)

        second = evaluate_multi_condition_alert("a1", conds, snap, dedupe_keys=seen)
        self.assertEqual(second["outcome"], "DEDUPED")

    def test_stale_data_blocks_trigger(self):
        conds = [{"field": "spot_price", "op": "gt", "value": 25800.0}]
        snap = {"spot_price": 25900.0, "source": "upstox", "source_ts": "old", "is_stale": True}
        res = evaluate_multi_condition_alert("a2", conds, snap)
        self.assertEqual(res["outcome"], "STALE_DATA")


if __name__ == "__main__":
    unittest.main()
