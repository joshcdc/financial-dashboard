from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import date
from typing import Any

from app.calculations import market_currency, quote_symbol
from app.config import alpaca_config


class ProviderError(RuntimeError):
    pass


def fetch_alpaca_quotes(holdings: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    us_holdings = [holding for holding in holdings if holding["market"] == "US"]
    if not us_holdings:
        return {}

    config = alpaca_config()
    if not config.is_configured:
        raise ProviderError("Alpaca API keys are missing. Add ALPACA_API_KEY_ID and ALPACA_API_SECRET_KEY to .env.")

    symbols = ",".join(sorted({holding["symbol"].upper() for holding in us_holdings}))
    params = urllib.parse.urlencode({"symbols": symbols, "feed": config.data_feed})
    url = f"https://data.alpaca.markets/v2/stocks/snapshots?{params}"
    request = urllib.request.Request(
        url,
        headers={
            "APCA-API-KEY-ID": config.api_key_id or "",
            "APCA-API-SECRET-KEY": config.api_secret_key or "",
            "User-Agent": "financial-dashboard/1.0",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # pragma: no cover - exercised through mocked API tests
        raise ProviderError(f"Alpaca quote fetch failed: {exc}") from exc

    snapshots = payload.get("snapshots", payload)
    results: dict[tuple[str, str], dict[str, Any]] = {}
    for holding in us_holdings:
        symbol = holding["symbol"].upper()
        snapshot = snapshots.get(symbol, {}) if isinstance(snapshots, dict) else {}
        latest_trade = snapshot.get("latestTrade") or {}
        daily_bar = snapshot.get("dailyBar") or {}
        previous_daily_bar = snapshot.get("prevDailyBar") or {}
        price = latest_trade.get("p") or daily_bar.get("c") or previous_daily_bar.get("c")
        if price is None:
            continue
        results[(holding["market"], symbol)] = {
            "price": float(price),
            "currency": market_currency(holding["market"]),
            "as_of_date": date.today().isoformat(),
            "provider": "Alpaca",
            "status": "ok",
            "error": None,
        }
    return results


def fetch_yahoo_quotes(holdings: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    if not holdings:
        return {}

    results: dict[tuple[str, str], dict[str, Any]] = {}
    for holding in holdings:
        lookup = quote_symbol(holding["market"], holding["symbol"])
        params = urllib.parse.urlencode({"range": "1d", "interval": "1d"})
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(lookup)}?{params}"
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 financial-dashboard/1.0"})

        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception:
            continue

        result = (payload.get("chart", {}).get("result") or [{}])[0]
        meta = result.get("meta") or {}
        price = meta.get("regularMarketPrice") or meta.get("previousClose")
        if price is None:
            continue

        results[(holding["market"], holding["symbol"])] = {
            "price": float(price),
            "currency": meta.get("currency") or market_currency(holding["market"]),
            "name": meta.get("shortName") or meta.get("longName"),
            "as_of_date": date.today().isoformat(),
            "provider": "Yahoo",
            "status": "ok",
            "error": None,
        }
    return results


def fetch_fx_rate(base: str, quote: str) -> dict[str, Any]:
    base = base.upper()
    quote = quote.upper()
    url = f"https://api.frankfurter.dev/v2/rate/{urllib.parse.quote(base)}/{urllib.parse.quote(quote)}"
    request = urllib.request.Request(url, headers={"User-Agent": "financial-dashboard/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # pragma: no cover - exercised through mocked API tests
        raise ProviderError(f"Frankfurter {base}/{quote} FX fetch failed: {exc}") from exc

    rate = payload.get("rate")
    if rate is None:
        raise ProviderError(f"Frankfurter response did not include {base}/{quote} rate")

    return {
        "base": base,
        "quote": quote,
        "rate": float(rate),
        "as_of_date": payload.get("date") or date.today().isoformat(),
        "provider": "Frankfurter",
    }


def fetch_usd_myr_rate() -> dict[str, Any]:
    return fetch_fx_rate("USD", "MYR")
