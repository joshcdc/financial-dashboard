import unittest

from app.calculations import convert_amount, display_symbol, position_math, quote_symbol


class CalculationTests(unittest.TestCase):
    def test_position_math_gain_loss(self):
        result = position_math(quantity=10, total_cost_basis=100, latest_price=12)
        self.assertEqual(result.average_cost, 10)
        self.assertEqual(result.market_value, 120)
        self.assertEqual(result.gain_loss, 20)
        self.assertEqual(result.gain_loss_percent, 0.2)

    def test_position_math_missing_price(self):
        result = position_math(quantity=10, total_cost_basis=100, latest_price=None)
        self.assertEqual(result.average_cost, 10)
        self.assertIsNone(result.market_value)
        self.assertIsNone(result.gain_loss)

    def test_symbol_mapping(self):
        self.assertEqual(display_symbol("US", "aapl"), "US.AAPL")
        self.assertEqual(quote_symbol("US", "aapl"), "AAPL")
        self.assertEqual(display_symbol("MY", "5296"), "MY.5296")
        self.assertEqual(quote_symbol("MY", "5296"), "5296.KL")

    def test_usd_myr_conversion(self):
        self.assertEqual(convert_amount(10, "USD", "MYR", 4.7), 47)
        self.assertEqual(convert_amount(47, "MYR", "USD", 4.7), 10)
        self.assertIsNone(convert_amount(47, "MYR", "USD", None))


if __name__ == "__main__":
    unittest.main()
