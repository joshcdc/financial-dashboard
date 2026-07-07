import json
import unittest
from unittest.mock import patch

from app.providers import fetch_alpaca_quotes, fetch_yahoo_quotes


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class ProviderTests(unittest.TestCase):
    def test_fetch_alpaca_quotes_ignores_non_us_holdings(self):
        with patch("app.providers.urllib.request.urlopen") as urlopen:
            result = fetch_alpaca_quotes([{"market": "MY", "symbol": "5296"}])

        self.assertEqual(result, {})
        urlopen.assert_not_called()

    def test_fetch_yahoo_quotes_uses_chart_metadata_for_my_symbol(self):
        payload = {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "currency": "MYR",
                            "shortName": "FFB",
                            "longName": "Farm Fresh Berhad",
                            "regularMarketPrice": 1.67,
                        }
                    }
                ]
            }
        }

        with patch("app.providers.urllib.request.urlopen", return_value=FakeResponse(payload)) as urlopen:
            result = fetch_yahoo_quotes([{"market": "MY", "symbol": "5296"}])

        request = urlopen.call_args.args[0]
        self.assertIn("finance/chart/5296.KL", request.full_url)
        self.assertEqual(result[("MY", "5296")]["price"], 1.67)
        self.assertEqual(result[("MY", "5296")]["currency"], "MYR")
        self.assertEqual(result[("MY", "5296")]["name"], "FFB")
        self.assertEqual(result[("MY", "5296")]["provider"], "Yahoo")


if __name__ == "__main__":
    unittest.main()
