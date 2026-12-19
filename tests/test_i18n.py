import unittest

from i18n import convert_fx, format_currency


class I18nMultiCurrencyTests(unittest.TestCase):
    def test_fx_reconciliation(self):
        self.assertEqual(convert_fx(8400.0, "INR", "USD"), 100.0)
        self.assertEqual(convert_fx(100.0, "USD", "INR"), 8400.0)
        self.assertEqual(format_currency(1234.5, "USD"), "$1,234.50")
        self.assertEqual(format_currency(1234.5, "INR"), "₹1,234.50")


if __name__ == "__main__":
    unittest.main()
