import tempfile
import unittest

from app import create_app
from market import MarketEngine
from planner import required_sip, sip_projection


class TestPlanner(unittest.TestCase):
    def test_zero_return(self):
        out = sip_projection(1000, 0, 2, initial=500)
        self.assertEqual(out["future_value"], 500 + 1000 * 24)
        self.assertEqual(out["growth"], 0)

    def test_required_sip_zero_return(self):
        out = required_sip(120000, 0, 10)
        self.assertEqual(out["required_monthly"], 1000.0)
        self.assertAlmostEqual(out["future_value"], 120000, delta=1)

    def test_growth_positive(self):
        out = sip_projection(1000, 12, 10)
        self.assertGreater(out["future_value"], out["total_invested"])

    def test_api(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/planner/sip?monthly=500&years=10&annual_return_pct=12").get_json()
        self.assertGreater(d["future_value"], d["total_invested"])
        g = c.get("/api/planner/goal?target=100000&years=10&annual_return_pct=12").get_json()
        self.assertGreater(g["required_monthly"], 0)
        self.assertEqual(c.get("/api/planner/sip?monthly=-1").status_code, 400)
        self.assertEqual(c.get("/planner").status_code, 200)


    def test_step_up_and_inflation(self):
        # Zero return, 10% step-up: year1 12x1000 + year2 12x1100 invested.
        out = sip_projection(1000, 0, 2, step_up_pct=10)
        self.assertEqual(out["total_invested"], 25200)
        self.assertEqual(out["future_value"], 25200)
        # Inflation-adjusted goal at zero return: nominal = 120000*1.1^10.
        goal = required_sip(120000, 0, 10, inflation_pct=10)
        self.assertAlmostEqual(goal["nominal_target"], 120000 * 1.1 ** 10, delta=1)
        self.assertAlmostEqual(goal["future_value"], goal["nominal_target"], delta=2)
        # Step-up lowers the required starting monthly vs flat.
        stepped = required_sip(120000, 0, 10, step_up_pct=10)
        self.assertLess(stepped["required_monthly"], goal["required_monthly"])


if __name__ == "__main__":
    unittest.main()
