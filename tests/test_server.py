import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import app.store as store
from app.providers import ProviderError
from app.server import (
    Handler,
    dashboard_payload,
    export_holdings,
    import_holdings,
    import_moomoo_positions,
    refresh_prices,
    sync_manual_price,
)
from http.server import ThreadingHTTPServer
import json
import threading
import urllib.error
import urllib.request


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        store.DB_PATH = Path(self.tempdir.name) / "dashboard.sqlite"
        store.migrate()

    def tearDown(self):
        self.tempdir.cleanup()

    def insert_holding(self, market="US", symbol="AAPL", quantity=10, cost=100, manual_price=None):
        with store.connect() as conn:
            conn.execute(
                """
                INSERT INTO holdings (market, symbol, quantity, total_cost_basis, manual_price, notes)
                VALUES (?, ?, ?, ?, ?, '')
                """,
                (market, symbol, quantity, cost, manual_price),
            )

    def insert_fx(self, rate=4.7, as_of_date=None):
        as_of_date = as_of_date or date.today().isoformat()
        with store.connect() as conn:
            conn.execute(
                """
                INSERT INTO fx_rates (base, quote, rate, as_of_date, provider)
                VALUES ('USD', 'MYR', ?, ?, 'test')
                """,
                (rate, as_of_date),
            )

    def test_dashboard_payload_mixed_market_totals(self):
        self.insert_holding("US", "AAPL", 10, 100)
        self.insert_holding("MY", "5296", 100, 200)
        self.insert_fx(4.7)
        with store.connect() as conn:
            conn.execute(
                """
                INSERT INTO prices (market, symbol, price, currency, as_of_date, provider)
                VALUES ('US', 'AAPL', 12, 'USD', '2026-07-03', 'test')
                """
            )
            conn.execute(
                """
                INSERT INTO prices (market, symbol, price, currency, as_of_date, provider)
                VALUES ('MY', '5296', 2.5, 'MYR', '2026-07-03', 'test')
                """
            )

        payload = dashboard_payload()
        self.assertEqual(payload["summary"]["valueMYR"], 814)
        self.assertAlmostEqual(payload["summary"]["valueUSD"], 120 + (250 / 4.7), places=4)
        self.assertEqual(payload["summary"]["marketValueMYR"], 814)
        self.assertAlmostEqual(payload["summary"]["marketValueUSD"], 120 + (250 / 4.7), places=4)
        self.assertEqual(payload["holdings"][0]["displaySymbol"], "MY.5296")
        self.assertEqual(payload["holdings"][1]["displaySymbol"], "US.AAPL")
        by_market = {item["label"]: item for item in payload["allocations"]["market"]}
        by_currency = {item["label"]: item for item in payload["allocations"]["currency"]}
        by_holding = {item["label"]: item for item in payload["allocations"]["holding"]}
        self.assertEqual(by_market["MY"]["valueMYR"], 250)
        self.assertEqual(by_market["US"]["valueMYR"], 564)
        self.assertEqual(by_currency["MYR"]["valueMYR"], 250)
        self.assertEqual(by_currency["USD"]["valueMYR"], 564)
        self.assertEqual(by_holding["5296"]["valueMYR"], 250)
        self.assertAlmostEqual(by_market["US"]["percent"], 564 / 814 * 100)

    def test_refresh_uses_alpaca_for_manual_us_holding_when_available(self):
        self.insert_holding("US", "AAPL", 100, 200, manual_price=2.5)
        self.insert_fx(4.7)

        with (
            patch(
                "app.server.fetch_alpaca_quotes",
                return_value={
                    ("US", "AAPL"): {
                        "price": 2.8,
                        "currency": "USD",
                        "as_of_date": date.today().isoformat(),
                        "provider": "Alpaca",
                        "status": "ok",
                        "error": None,
                    }
                },
            ) as alpaca_mock,
            patch("app.server.fetch_yahoo_quotes") as yahoo_mock,
            patch("app.server.fetch_usd_myr_rate") as fx_mock,
        ):
            result = refresh_prices()

        self.assertTrue(result["ok"])
        alpaca_mock.assert_called_once()
        self.assertEqual(alpaca_mock.call_args.args[0][0]["market"], "US")
        yahoo_mock.assert_not_called()
        fx_mock.assert_not_called()
        holding = result["dashboard"]["holdings"][0]
        self.assertEqual(holding["latestPrice"], 2.8)
        self.assertEqual(holding["price"]["providerLabel"], "Alpaca")
        self.assertEqual(holding["gainLossLocal"], 80)

    def test_refresh_marks_manual_holding_stale_when_alpaca_fails(self):
        self.insert_holding("US", "VOO", 2, 100, manual_price=55)
        self.insert_fx(4.7)

        with patch("app.server.fetch_alpaca_quotes", side_effect=ProviderError("temporary outage")):
            result = refresh_prices()

        self.assertFalse(result["ok"])
        holding = result["dashboard"]["holdings"][0]
        self.assertEqual(holding["latestPrice"], 55)
        self.assertEqual(holding["price"]["status"], "stale")
        self.assertEqual(holding["price"]["providerLabel"], "Manual")
        self.assertIn("temporary outage", holding["price"]["error"])
        self.assertEqual(holding["gainLossLocal"], 10)

    def test_refresh_records_missing_alpaca_credentials_for_us_holding(self):
        self.insert_holding("US", "LITE", 10, 100)
        self.insert_fx(4.7)

        with patch("app.server.fetch_alpaca_quotes", side_effect=ProviderError("Alpaca API keys are missing.")):
            result = refresh_prices()

        self.assertFalse(result["ok"])
        holding = result["dashboard"]["holdings"][0]
        self.assertIsNone(holding["latestPrice"])
        self.assertEqual(holding["price"]["status"], "error")
        self.assertEqual(holding["price"]["providerLabel"], "Alpaca")
        self.assertIn("Alpaca API keys are missing", holding["price"]["error"])

    def test_refresh_uses_alpaca_for_us_quote(self):
        self.insert_holding("US", "LITE", 2, 100)
        self.insert_fx(4.7)

        with patch(
            "app.server.fetch_alpaca_quotes",
            return_value={
                ("US", "LITE"): {
                    "price": 52.5,
                    "currency": "USD",
                    "as_of_date": "2026-07-03",
                    "provider": "Alpaca",
                    "status": "ok",
                    "error": None,
                }
            },
        ) as alpaca_mock:
            result = refresh_prices()

        self.assertTrue(result["ok"])
        alpaca_mock.assert_called_once()
        holding = result["dashboard"]["holdings"][0]
        self.assertEqual(holding["latestPrice"], 52.5)
        self.assertEqual(holding["price"]["providerLabel"], "Alpaca")
        self.assertEqual(holding["gainLossLocal"], 5)

    def test_refresh_uses_yahoo_for_my_quote(self):
        self.insert_holding("MY", "5296", 100, 200)
        self.insert_fx(4.7)

        with (
            patch("app.server.fetch_alpaca_quotes") as alpaca_mock,
            patch(
                "app.server.fetch_yahoo_quotes",
                return_value={
                    ("MY", "5296"): {
                        "price": 2.5,
                        "currency": "MYR",
                        "name": "FFB",
                        "as_of_date": "2026-07-03",
                        "provider": "Yahoo",
                        "status": "ok",
                        "error": None,
                    }
                },
            ) as yahoo_mock,
        ):
            result = refresh_prices()

        self.assertTrue(result["ok"])
        alpaca_mock.assert_not_called()
        yahoo_mock.assert_called_once()
        self.assertEqual(yahoo_mock.call_args.args[0][0]["market"], "MY")
        holding = result["dashboard"]["holdings"][0]
        self.assertEqual(holding["latestPrice"], 2.5)
        self.assertEqual(holding["price"]["providerLabel"], "Yahoo")
        self.assertEqual(holding["displayTicker"], "FFB (5296)")

    def test_alpaca_failure_does_not_stale_my_holding(self):
        self.insert_holding("US", "LITE", 2, 100)
        self.insert_holding("MY", "5296", 100, 200)
        self.insert_fx(4.7)

        with (
            patch("app.server.fetch_alpaca_quotes", side_effect=ProviderError("temporary outage")),
            patch(
                "app.server.fetch_yahoo_quotes",
                return_value={
                    ("MY", "5296"): {
                        "price": 2.5,
                        "currency": "MYR",
                        "as_of_date": date.today().isoformat(),
                        "provider": "Yahoo",
                        "status": "ok",
                        "error": None,
                    }
                },
            ),
        ):
            result = refresh_prices()

        self.assertFalse(result["ok"])
        by_symbol = {holding["displaySymbol"]: holding for holding in result["dashboard"]["holdings"]}
        self.assertEqual(by_symbol["US.LITE"]["price"]["status"], "error")
        self.assertEqual(by_symbol["US.LITE"]["price"]["providerLabel"], "Alpaca")
        self.assertEqual(by_symbol["MY.5296"]["latestPrice"], 2.5)
        self.assertEqual(by_symbol["MY.5296"]["price"]["status"], "ok")
        self.assertEqual(by_symbol["MY.5296"]["price"]["providerLabel"], "Yahoo")
        self.assertEqual(result["refreshSummary"]["refreshed"], 1)
        self.assertEqual(result["refreshSummary"]["failed"], 1)
        self.assertEqual(result["dashboard"]["lastRefreshAttempt"]["status"], "error")

    def test_refresh_keeps_cached_price_when_alpaca_fails(self):
        self.insert_holding("US", "LITE", 2, 100)
        self.insert_fx(4.7)
        with store.connect() as conn:
            conn.execute(
                """
                INSERT INTO prices (market, symbol, price, currency, as_of_date, provider)
                VALUES ('US', 'LITE', 50, 'USD', '2026-07-02', 'Alpaca Market Data')
                """
            )

        with patch("app.server.fetch_alpaca_quotes", side_effect=ProviderError("temporary outage")):
            result = refresh_prices()

        self.assertFalse(result["ok"])
        holding = result["dashboard"]["holdings"][0]
        self.assertEqual(holding["latestPrice"], 50)
        self.assertEqual(holding["price"]["status"], "stale")
        self.assertIn("temporary outage", holding["price"]["error"])
        self.assertEqual(holding["gainLossLocal"], 0)
        self.assertEqual(result["refreshSummary"]["stale"], 1)

    def test_dashboard_quality_indicators(self):
        self.insert_holding("US", "AAPL", 10, 100)
        self.insert_holding("MY", "5296", 100, 200)
        self.insert_fx(4.7)
        with store.connect() as conn:
            conn.execute(
                """
                INSERT INTO prices (market, symbol, price, currency, as_of_date, provider, status)
                VALUES ('US', 'AAPL', 12, 'USD', ?, 'Alpaca', 'ok')
                """,
                (date.today().isoformat(),),
            )
            conn.execute(
                """
                INSERT INTO prices (market, symbol, price, currency, as_of_date, provider, status, error)
                VALUES ('MY', '5296', 2.5, 'MYR', ?, 'Yahoo', 'stale', 'Not refreshed')
                """,
                (date.today().isoformat(),),
            )

        quality = dashboard_payload()["quality"]
        self.assertEqual(quality["prices"]["label"], "Some prices stale")
        self.assertEqual(quality["prices"]["stale"], 1)
        self.assertEqual(quality["fx"]["label"], "FX fresh")

    def test_import_export_holdings_json_and_csv(self):
        payload = json.dumps(
            {
                "holdings": [
                    {
                        "market": "US",
                        "symbol": "AAPL",
                        "quantity": 3,
                        "averageCost": 10,
                        "manualPrice": 12,
                        "notes": "core",
                    }
                ]
            }
        )
        result = import_holdings(payload, "json")
        self.assertEqual(result["imported"], 1)
        holding = result["dashboard"]["holdings"][0]
        self.assertEqual(holding["totalCostBasis"], 30)
        self.assertEqual(holding["manualPrice"], 12)

        csv_export = export_holdings("csv")
        self.assertIn("market,symbol,displayName,quantity,averageCost,totalCostBasis,manualPrice,notes", csv_export)
        self.assertIn("US,AAPL", csv_export)

        csv_payload = "market,symbol,quantity,averageCost,totalCostBasis,manualPrice,notes\nMY,5296,100,2,,,\n"
        result = import_holdings(csv_payload, "csv")
        self.assertEqual(result["imported"], 1)
        by_symbol = {holding["displaySymbol"]: holding for holding in result["dashboard"]["holdings"]}
        self.assertEqual(by_symbol["MY.5296"]["totalCostBasis"], 200)

    def test_import_migrates_old_db_and_displays_my_name(self):
        self.tempdir.cleanup()
        self.tempdir = tempfile.TemporaryDirectory()
        store.DB_PATH = Path(self.tempdir.name) / "dashboard.sqlite"
        with store.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE holdings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    market TEXT NOT NULL CHECK (market IN ('US', 'MY')),
                    symbol TEXT NOT NULL,
                    quantity REAL NOT NULL CHECK (quantity > 0),
                    total_cost_basis REAL NOT NULL CHECK (total_cost_basis >= 0),
                    manual_price REAL,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (market, symbol)
                );
                """
            )

        result = import_holdings(
            json.dumps(
                {
                    "holdings": [
                        {
                            "market": "MY",
                            "symbol": "5296",
                            "displayName": "FFB",
                            "quantity": 100,
                            "averageCost": 2,
                        }
                    ]
                }
            ),
            "json",
        )

        holding = result["dashboard"]["holdings"][0]
        self.assertEqual(holding["displayTicker"], "FFB (5296)")

    def test_import_export_endpoints(self):
        self.insert_holding("US", "AAPL", 3, 30, manual_price=12)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_address[1]}"
            with urllib.request.urlopen(f"{base_url}/api/export?format=json", timeout=5) as response:
                export_payload = json.loads(response.read().decode("utf-8"))
            self.assertEqual(export_payload["holdings"][0]["symbol"], "AAPL")

            body = json.dumps(
                {
                    "holdings": [
                        {
                            "market": "MY",
                            "symbol": "5296",
                            "quantity": 100,
                            "averageCost": 2,
                            "manualPrice": None,
                            "notes": "",
                        }
                    ]
                }
            ).encode("utf-8")
            request = urllib.request.Request(
                f"{base_url}/api/import?format=json",
                data=body,
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                import_payload = json.loads(response.read().decode("utf-8"))
            self.assertEqual(import_payload["imported"], 1)
            symbols = {holding["displaySymbol"] for holding in import_payload["dashboard"]["holdings"]}
            self.assertIn("MY.5296", symbols)
        finally:
            server.shutdown()
            server.server_close()

    def test_moomoo_status_and_import_endpoints(self):
        snapshot = {
            "ok": True,
            "config": {"host": "127.0.0.1", "port": 11111, "trdEnv": "REAL", "trdMarkets": ["US"], "accountId": None},
            "cash": {"cash": 1000, "currency": "USD"},
            "positions": [
                {
                    "market": "US",
                    "symbol": "AAPL",
                    "quantity": 3,
                    "averageCost": 10,
                    "totalCostBasis": 30,
                    "marketPrice": 20,
                    "marketValue": 60,
                    "currency": "USD",
                    "manualPrice": None,
                    "notes": "Imported from Moomoo",
                }
            ],
            "rawPositionCount": 1,
            "skipped": [],
            "warnings": [],
        }
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_address[1]}"
            with (
                patch("app.server.moomoo_status", return_value={"ok": True, "message": "ready"}),
                patch("app.server.fetch_moomoo_snapshot", return_value=snapshot),
                patch("app.server.fetch_fx_rate", return_value={
                    "base": "USD",
                    "quote": "MYR",
                    "rate": 4.7,
                    "as_of_date": date.today().isoformat(),
                    "provider": "Frankfurter",
                }),
            ):
                with urllib.request.urlopen(f"{base_url}/api/moomoo/status", timeout=5) as response:
                    status_payload = json.loads(response.read().decode("utf-8"))
                self.assertTrue(status_payload["ok"])

                request = urllib.request.Request(f"{base_url}/api/moomoo/import", data=b"{}", method="POST")
                with urllib.request.urlopen(request, timeout=5) as response:
                    import_payload = json.loads(response.read().decode("utf-8"))
                self.assertEqual(import_payload["imported"], 1)
                self.assertEqual(import_payload["dashboard"]["holdings"][0]["displaySymbol"], "US.AAPL")
        finally:
            server.shutdown()
            server.server_close()

    def test_moomoo_status_endpoint_returns_unavailable_json(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch(
                "app.server.moomoo_status",
                return_value={"ok": False, "message": "Could not connect to Moomoo OpenD", "config": {"host": "127.0.0.1", "port": 11111}},
            ):
                with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/moomoo/status", timeout=5) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            self.assertFalse(payload["ok"])
            self.assertIn("Could not connect to Moomoo OpenD", payload["message"])
        finally:
            server.shutdown()
            server.server_close()

    def test_moomoo_import_stores_hkd_cash_and_adds_it_to_totals(self):
        snapshot = {
            "ok": True,
            "config": {"host": "127.0.0.1", "port": 11111, "trdEnv": "REAL", "trdMarkets": ["US"], "accountId": None},
            "cash": {"cash": 1000, "currency": "HKD"},
            "positions": [
                {
                    "market": "US",
                    "symbol": "AAPL",
                    "quantity": 3,
                    "averageCost": 10,
                    "totalCostBasis": 30,
                    "marketPrice": 20,
                    "marketValue": 60,
                    "currency": "USD",
                    "manualPrice": None,
                    "notes": "Imported from Moomoo",
                }
            ],
            "rawPositionCount": 1,
            "skipped": [],
            "warnings": [],
        }

        def fake_fx(base, quote):
            rates = {
                ("USD", "MYR"): 4.7,
                ("HKD", "MYR"): 0.6,
            }
            return {
                "base": base,
                "quote": quote,
                "rate": rates[(base, quote)],
                "as_of_date": date.today().isoformat(),
                "provider": "Frankfurter",
            }

        with (
            patch("app.server.fetch_moomoo_snapshot", return_value=snapshot),
            patch("app.server.fetch_fx_rate", side_effect=fake_fx) as fx_mock,
        ):
            result = import_moomoo_positions()

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["cash"]["valueMYR"], 600)
        self.assertAlmostEqual(result["cash"]["valueUSD"], 600 / 4.7)
        self.assertIn(("USD", "MYR"), [call.args for call in fx_mock.call_args_list])
        self.assertIn(("HKD", "MYR"), [call.args for call in fx_mock.call_args_list])
        dashboard = dashboard_payload()
        self.assertEqual(dashboard["cash"]["valueMYR"], 600)
        self.assertAlmostEqual(dashboard["cash"]["valueUSD"], 600 / 4.7)
        self.assertEqual(dashboard["summary"]["marketValueMYR"], 282)
        self.assertEqual(dashboard["summary"]["marketValueUSD"], 60)
        self.assertEqual(dashboard["summary"]["valueMYR"], 882)
        self.assertAlmostEqual(dashboard["summary"]["valueUSD"], 60 + (600 / 4.7))
        self.assertEqual(dashboard["holdings"][0]["latestPrice"], 20)
        self.assertEqual(dashboard["holdings"][0]["price"]["providerLabel"], "Moomoo")

    def test_moomoo_import_refreshes_usd_myr_even_without_cash(self):
        snapshot = {
            "ok": True,
            "config": {"host": "127.0.0.1", "port": 11111, "trdEnv": "REAL", "trdMarkets": ["US"], "accountId": None},
            "cash": {},
            "positions": [
                {
                    "market": "US",
                    "symbol": "AAPL",
                    "quantity": 3,
                    "averageCost": 10,
                    "totalCostBasis": 30,
                    "marketPrice": 20,
                    "marketValue": 60,
                    "currency": "USD",
                    "manualPrice": None,
                    "notes": "Imported from Moomoo",
                }
            ],
            "rawPositionCount": 1,
            "skipped": [],
            "warnings": [],
        }

        with (
            patch("app.server.fetch_moomoo_snapshot", return_value=snapshot),
            patch(
                "app.server.fetch_fx_rate",
                return_value={
                    "base": "USD",
                    "quote": "MYR",
                    "rate": 4.7,
                    "as_of_date": date.today().isoformat(),
                    "provider": "Frankfurter",
                },
            ) as fx_mock,
        ):
            result = import_moomoo_positions()

        self.assertIn(("USD", "MYR"), [call.args for call in fx_mock.call_args_list])
        self.assertEqual(result["dashboard"]["fx"]["rate"], 4.7)

    def test_moomoo_import_accepts_alternate_cash_fields(self):
        snapshot = {
            "ok": True,
            "config": {"host": "127.0.0.1", "port": 11111, "trdEnv": "REAL", "trdMarkets": ["US"], "accountId": None},
            "cash": {"cash_balance": 500, "cash_currency": "HKD"},
            "positions": [],
            "rawPositionCount": 0,
            "skipped": [],
            "warnings": [],
        }

        def fake_fx(base, quote):
            return {
                "base": base,
                "quote": quote,
                "rate": 4.7 if base == "USD" else 0.6,
                "as_of_date": date.today().isoformat(),
                "provider": "Frankfurter",
            }

        with (
            patch("app.server.fetch_moomoo_snapshot", return_value=snapshot),
            patch("app.server.fetch_fx_rate", side_effect=fake_fx),
        ):
            import_moomoo_positions()

        dashboard = dashboard_payload()
        self.assertEqual(dashboard["cash"]["balances"][0]["amount"], 500)
        self.assertEqual(dashboard["summary"]["valueMYR"], 300)

    def test_sync_manual_price_removes_stale_override(self):
        self.insert_holding("US", "AAPL", 10, 100, manual_price=12)
        with store.connect() as conn:
            sync_manual_price(
                conn,
                {"market": "US", "symbol": "AAPL", "manual_price": 12},
            )

        self.assertEqual(dashboard_payload()["holdings"][0]["latestPrice"], 12)

        with store.connect() as conn:
            conn.execute("UPDATE holdings SET manual_price = NULL WHERE market = 'US' AND symbol = 'AAPL'")
            sync_manual_price(
                conn,
                {"market": "US", "symbol": "AAPL", "manual_price": None},
            )

        payload = dashboard_payload()
        self.assertIsNone(payload["holdings"][0]["latestPrice"])
        self.assertIsNone(payload["holdings"][0]["gainLossLocal"])

    def test_duplicate_holding_returns_json_error(self):
        self.insert_holding("MY", "5296", 100, 200)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            body = json.dumps(
                {
                    "market": "MY",
                    "symbol": "5296",
                    "quantity": 100,
                    "totalCostBasis": 200,
                }
            ).encode("utf-8")
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}/api/holdings",
                data=body,
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(request, timeout=5)
            payload = json.loads(raised.exception.read().decode("utf-8"))
            self.assertEqual(raised.exception.code, 400)
            self.assertEqual(payload["error"], "That holding already exists. Edit the existing row instead.")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
