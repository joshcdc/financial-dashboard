import unittest
from unittest.mock import patch

from app.config import MoomooConfig
from app.moomoo_client import fetch_moomoo_snapshot, map_position, moomoo_status


class FakeFrame:
    def __init__(self, rows):
        self.rows = rows

    def to_dict(self, mode):
        self.assert_mode = mode
        return self.rows


class FakeContext:
    closed = False
    order_methods_called = False

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs

    def accinfo_query(self, **kwargs):
        return 0, FakeFrame([{"cash": 1234.5, "total_assets": 2345.6, "currency": "USD"}])

    def position_list_query(self, **kwargs):
        return 0, FakeFrame(
            [
                {"code": "US.AAPL", "qty": 3, "cost_price": 10},
                {"code": "MY.5296", "qty": 100, "cost_price": 2},
            ]
        )

    def close(self):
        self.closed = True

    def place_order(self, *args, **kwargs):
        self.order_methods_called = True
        raise AssertionError("Order placement must not be called")


class FakeMoomooSdk:
    RET_OK = 0
    contexts = []

    class TrdEnv:
        REAL = "REAL"
        SIMULATE = "SIMULATE"

    class TrdMarket:
        US = "US"
        MY = "MY"

    @classmethod
    def OpenSecTradeContext(cls, *args, **kwargs):
        context = FakeContext(*args, **kwargs)
        cls.contexts.append(context)
        return context


class BrokenMoomooSdk:
    class TrdEnv:
        REAL = "REAL"

    class TrdMarket:
        US = "US"

    @staticmethod
    def OpenSecTradeContext(*args, **kwargs):
        raise OSError("OpenD refused connection")


class UsOnlyMoomooSdk(FakeMoomooSdk):
    class TrdMarket:
        US = "US"


class MoomooClientTests(unittest.TestCase):
    def setUp(self):
        FakeMoomooSdk.contexts = []
        UsOnlyMoomooSdk.contexts = []

    def config(self):
        return MoomooConfig(
            host="127.0.0.1",
            port=11111,
            trd_env="REAL",
            trd_markets=("US",),
            account_id=None,
        )

    def multi_market_config(self):
        return MoomooConfig(
            host="127.0.0.1",
            port=11111,
            trd_env="REAL",
            trd_markets=("US", "MY"),
            account_id=None,
        )

    def test_maps_us_and_my_positions(self):
        with patch("app.moomoo_client.ensure_opend_reachable"):
            snapshot = fetch_moomoo_snapshot(self.config(), sdk=FakeMoomooSdk)

        self.assertTrue(snapshot["ok"])
        self.assertEqual(snapshot["cash"]["cash"], 1234.5)
        self.assertEqual(len(snapshot["positions"]), 2)
        self.assertEqual(snapshot["positions"][0]["market"], "US")
        self.assertEqual(snapshot["positions"][0]["symbol"], "AAPL")
        self.assertEqual(snapshot["positions"][0]["totalCostBasis"], 30)
        self.assertEqual(snapshot["positions"][1]["market"], "MY")
        self.assertEqual(snapshot["positions"][1]["symbol"], "5296")
        self.assertFalse(any(context.order_methods_called for context in FakeMoomooSdk.contexts))

    def test_duplicate_positions_are_collapsed_across_market_queries(self):
        with patch("app.moomoo_client.ensure_opend_reachable"):
            snapshot = fetch_moomoo_snapshot(self.multi_market_config(), sdk=FakeMoomooSdk)

        self.assertEqual(len(snapshot["positions"]), 2)
        self.assertEqual({position["market"] for position in snapshot["positions"]}, {"US", "MY"})
        self.assertIn("Skipped duplicate Moomoo position: US.AAPL", snapshot["skipped"])
        self.assertIn("Skipped duplicate Moomoo position: MY.5296", snapshot["skipped"])

    def test_unsupported_trade_market_is_skipped_without_raw_context(self):
        with patch("app.moomoo_client.ensure_opend_reachable"):
            snapshot = fetch_moomoo_snapshot(self.multi_market_config(), sdk=UsOnlyMoomooSdk)

        self.assertEqual(len(snapshot["positions"]), 2)
        self.assertEqual(len(UsOnlyMoomooSdk.contexts), 1)
        self.assertIn("MY: Moomoo SDK does not expose trade market MY", snapshot["warnings"][0])

    def test_symbol_mapping_supports_suffixes(self):
        self.assertEqual(map_position({"code": "AAPL.US", "qty": 1, "cost_price": 2})[0]["market"], "US")
        self.assertEqual(map_position({"code": "5296.KL", "qty": 1, "cost_price": 2})[0]["market"], "MY")
        self.assertEqual(map_position({"code": "5296", "qty": 1, "cost_price": 2})[0]["symbol"], "5296")

    def test_position_mapping_includes_broker_market_value_when_available(self):
        position, warning = map_position({"code": "US.AAPL", "qty": 2, "cost_price": 10, "market_val": 25})

        self.assertIsNone(warning)
        self.assertEqual(position["marketValue"], 25)
        self.assertEqual(position["valueUSD"] if "valueUSD" in position else None, None)
        self.assertEqual(position["currency"], "USD")

    def test_status_uses_moomoo_context_without_querying_orders(self):
        with patch("app.moomoo_client.ensure_opend_reachable"):
            status = moomoo_status(self.config(), sdk=FakeMoomooSdk)

        self.assertTrue(status["ok"])
        self.assertEqual(status["config"]["port"], 11111)
        self.assertFalse(any(context.order_methods_called for context in FakeMoomooSdk.contexts))

    def test_opend_unavailable_returns_friendly_status(self):
        with patch("socket.create_connection", side_effect=OSError("timed out")):
            status = moomoo_status(self.config(), sdk=FakeMoomooSdk)

        self.assertFalse(status["ok"])
        self.assertIn("Could not connect to Moomoo OpenD", status["message"])


if __name__ == "__main__":
    unittest.main()
