import json
import subprocess
import textwrap
import unittest
from pathlib import Path


class FrontendBehaviorTests(unittest.TestCase):
    def run_app_script(self, assertions):
        app_js = Path("static/app.js").read_text()
        wrapped_assertions = f"(async () => {{\n{assertions}\n}})()"
        script = f"""
        (async () => {{
        const fs = require("fs");
        const vm = require("vm");
        const elements = {{}};
        function element(id) {{
          if (!elements[id]) {{
            elements[id] = {{
              id,
              value: "",
              textContent: "",
              className: "",
              dataset: {{}},
              style: {{}},
              innerHTML: "",
              addEventListener() {{}},
              classList: {{ toggle() {{}}, add() {{}}, remove() {{}} }},
              setAttribute() {{}},
              reset() {{}},
            }};
          }}
          return elements[id];
        }}
        const document = {{
          getElementById: element,
          querySelectorAll() {{ return []; }},
          querySelector() {{ return null; }},
          addEventListener() {{}},
        }};
        const IntlRef = Intl;
        const context = {{
          console,
          elements,
          Intl: IntlRef,
          Number,
          String,
          Boolean,
          Error,
          JSON,
          document,
          alert(message) {{ context.alerts.push(message); }},
          alerts: [],
          confirm() {{ return true; }},
          fetchCalls: [],
          fetch: async (path, options = {{}}) => {{
            context.fetchCalls.push({{ path, method: options.method || "GET" }});
            return {{
              ok: true,
              text: async () => JSON.stringify({{
                dashboard: {{
                  holdings: [],
                  summary: {{ valueMYR: 0, valueUSD: 0, marketValueMYR: 0, marketValueUSD: 0, gainMYR: 0, gainUSD: 0, gainLossPercent: null }},
                  allocations: {{ market: [], currency: [], holding: [], netAssets: [] }},
                  quality: {{ prices: {{ status: "empty", label: "No holdings" }}, fx: {{ status: "error", label: "FX unavailable" }} }},
                  fx: null,
                  lastRefresh: null,
                  lastRefreshAttempt: null,
                  providerNote: "test",
                }},
                imported: 1,
              }}),
            }};
          }},
        }};
        vm.createContext(context);
        vm.runInContext(fs.readFileSync("static/app.js", "utf8"), context);
        await vm.runInContext({json.dumps(wrapped_assertions)}, context);
        }})().catch((error) => {{
          console.error(error);
          process.exit(1);
        }});
        """
        result = subprocess.run(
            ["node", "-e", script],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr or result.stdout)
        return result.stdout.strip()

    def test_sorting_helpers_cover_phase_three_columns(self):
        assertions = textwrap.dedent(
            """
            const holdings = [
              { market: "US", symbol: "ZZZ", displayTicker: "ZZZ", valueMYR: 30, gainLossLocal: -1, gainLossPercent: -5, latestPrice: 3, price: { status: "ok", providerLabel: "Alpaca" } },
              { market: "MY", symbol: "1111", displayTicker: "AAA (1111)", valueMYR: 10, gainLossLocal: 2, gainLossPercent: 20, latestPrice: 1, price: { status: "stale", providerLabel: "Yahoo" } },
            ];
            state.sort = { key: "valueMYR", direction: "desc" };
            if (sortedHoldings(holdings)[0].symbol !== "ZZZ") throw new Error("value sort failed");
            state.sort = { key: "gainLossPercent", direction: "desc" };
            if (sortedHoldings(holdings)[0].symbol !== "1111") throw new Error("percent sort failed");
            state.sort = { key: "market", direction: "asc" };
            if (sortedHoldings(holdings)[0].market !== "MY") throw new Error("market sort failed");
            state.sort = { key: "source", direction: "asc" };
            if (sortedHoldings(holdings).length !== 2) throw new Error("source sort failed");
            console.log("ok");
            """
        )
        self.assertEqual(self.run_app_script(assertions), "ok")

    def test_filter_helpers_cover_phase_three_filters(self):
        assertions = textwrap.dedent(
            """
            const holding = { market: "US", gainLossLocal: 5, manualPrice: 12, price: { status: "ok" } };
            state.filter = "GAINERS";
            if (!filterHolding(holding)) throw new Error("gainer filter failed");
            state.filter = "LOSERS";
            if (filterHolding(holding)) throw new Error("loser filter failed");
            state.filter = "MANUAL";
            if (!filterHolding(holding)) throw new Error("manual filter failed");
            state.filter = "ISSUES";
            if (filterHolding(holding)) throw new Error("issues filter failed");
            state.filter = "ISSUES";
            if (!filterHolding({ ...holding, price: { status: "stale" } })) throw new Error("stale filter failed");
            console.log("ok");
            """
        )
        self.assertEqual(self.run_app_script(assertions), "ok")

    def test_table_rows_are_read_only(self):
        assertions = textwrap.dedent(
            """
            const holding = {
              id: 1,
              market: "US",
              symbol: "AAPL",
              displayTicker: "AAPL",
              currency: "USD",
              quantity: 3,
              totalCostBasis: 30,
              averageCost: 10,
              latestPrice: 12,
              marketValueLocal: 36,
              gainLossLocal: 6,
              gainLossPercent: 20,
              valueMYR: 169.2,
              notes: "core",
              price: { status: "ok", providerLabel: "Alpaca", as_of_date: "2026-07-06" },
            };
            state.dashboard = { holdings: [holding] };
            renderRows();
            const html = elements["holdings-body"].innerHTML;
            if (html.includes("data-inline-field")) throw new Error("inline field still rendered");
            if (html.includes("inline-save")) throw new Error("inline save still rendered");
            if (!html.includes(">Edit<")) throw new Error("side-form edit action missing");
            if (!html.includes("$12.00")) throw new Error("latest price is not read-only text");
            console.log("ok");
            """
        )
        self.assertEqual(self.run_app_script(assertions), "ok")

    def test_refresh_button_uses_moomoo_without_success_alert(self):
        assertions = textwrap.dedent(
            """
            const button = elements["refresh-button"];
            button.textContent = "Refresh";
            fetchCalls.length = 0;
            alerts.length = 0;
            await syncMoomoo(button);
            if (fetchCalls.length !== 1) throw new Error("refresh did not call API once");
            if (fetchCalls[0].path !== "/api/moomoo/import") throw new Error("refresh did not use Moomoo import");
            if (alerts.length !== 0) throw new Error("success alert should not be shown");
            if (button.textContent !== "Refresh") throw new Error("refresh label was not restored");
            console.log("ok");
            """
        )
        self.assertEqual(self.run_app_script(assertions), "ok")


if __name__ == "__main__":
    unittest.main()
