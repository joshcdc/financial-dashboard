from __future__ import annotations

import csv
import io
import json
import sqlite3
import urllib.parse
from datetime import date
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from app.calculations import (
    convert_amount,
    display_symbol,
    market_currency,
    pct,
    position_math,
    quote_symbol,
)
from app.moomoo_client import MoomooError, fetch_moomoo_snapshot, moomoo_status
from app.providers import ProviderError, fetch_alpaca_quotes, fetch_fx_rate, fetch_usd_myr_rate, fetch_yahoo_quotes
from app.store import connect, migrate, row_to_dict, rows_to_dicts

ROOT = Path(__file__).resolve().parent.parent
STATIC_ROOT = ROOT / "static"

PROVIDER_LABELS = {
    "Alpaca Market Data": "Alpaca",
    "Yahoo Finance unofficial": "Yahoo",
    "Manual override": "Manual",
    "manual": "Manual",
}


def json_response(handler: SimpleHTTPRequestHandler, status: int, payload: Any) -> None:
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    handler.wfile.write(encoded)


def file_response(handler: SimpleHTTPRequestHandler, content_type: str, filename: str, body: str) -> None:
    encoded = body.encode("utf-8")
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", f"{content_type}; charset=utf-8")
    handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    handler.wfile.write(encoded)


def error_response(handler: SimpleHTTPRequestHandler, status: int, message: str) -> None:
    json_response(handler, status, {"error": message})


def read_json(handler: SimpleHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length == 0:
        return {}
    return json.loads(handler.rfile.read(length).decode("utf-8"))


def read_text(handler: SimpleHTTPRequestHandler) -> str:
    length = int(handler.headers.get("Content-Length", "0"))
    if length == 0:
        return ""
    return handler.rfile.read(length).decode("utf-8")


def validate_holding(data: dict[str, Any]) -> dict[str, Any]:
    market = str(data.get("market", "")).upper().strip()
    symbol = str(data.get("symbol", "")).upper().strip()
    if market not in {"US", "MY"}:
        raise ValueError("Market must be US or MY")
    if not symbol:
        raise ValueError("Symbol is required")
    quantity = float(data.get("quantity", 0))
    total_cost_basis = float(data.get("totalCostBasis", data.get("total_cost_basis", 0)))
    if quantity <= 0:
        raise ValueError("Quantity must be greater than zero")
    if total_cost_basis < 0:
        raise ValueError("Total cost basis cannot be negative")
    manual_price_raw = data.get("manualPrice", data.get("manual_price"))
    manual_price = None if manual_price_raw in ("", None) else float(manual_price_raw)
    if manual_price is not None and manual_price < 0:
        raise ValueError("Manual price cannot be negative")
    display_name_raw = data.get("displayName", data.get("display_name"))
    display_name = None if display_name_raw in (None, "") else str(display_name_raw).strip()
    return {
        "market": market,
        "symbol": symbol,
        "display_name": display_name or None,
        "quantity": quantity,
        "total_cost_basis": total_cost_basis,
        "manual_price": manual_price,
        "notes": str(data.get("notes", "")).strip(),
    }


def display_ticker(market: str, symbol: str, display_name: str | None) -> str:
    if market == "MY" and display_name and display_name.upper() != symbol.upper():
        return f"{display_name} ({symbol})"
    return symbol


def import_holding_payload(data: dict[str, Any]) -> dict[str, Any]:
    payload = dict(data)
    total_cost_raw = payload.get("totalCostBasis", payload.get("total_cost_basis"))
    if total_cost_raw in (None, ""):
        quantity = float(payload.get("quantity", 0))
        average_cost = float(payload.get("averageCost", payload.get("average_cost", 0)))
        payload["totalCostBasis"] = quantity * average_cost
    return validate_holding(payload)


def export_holdings(format_name: str) -> str:
    migrate()
    with connect() as conn:
        holdings = rows_to_dicts(conn.execute("SELECT * FROM holdings ORDER BY market, symbol").fetchall())

    rows = []
    for holding in holdings:
        average_cost = (
            holding["total_cost_basis"] / holding["quantity"] if holding["quantity"] > 0 else None
        )
        rows.append(
            {
                "market": holding["market"],
                "symbol": holding["symbol"],
                "quantity": holding["quantity"],
                "averageCost": average_cost,
                "totalCostBasis": holding["total_cost_basis"],
                "manualPrice": holding["manual_price"],
                "notes": holding["notes"],
                "displayName": holding.get("display_name"),
            }
        )

    if format_name == "csv":
        output = io.StringIO()
        fieldnames = ["market", "symbol", "displayName", "quantity", "averageCost", "totalCostBasis", "manualPrice", "notes"]
        writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        return output.getvalue()

    return json.dumps({"holdings": rows}, indent=2)


def parse_import_payload(body: str, format_name: str) -> list[dict[str, Any]]:
    if format_name == "csv":
        return list(csv.DictReader(io.StringIO(body)))
    payload = json.loads(body or "{}")
    if isinstance(payload, list):
        return payload
    return payload.get("holdings", [])


def import_holdings(body: str, format_name: str) -> dict[str, Any]:
    migrate()
    rows = parse_import_payload(body, format_name)
    imported = 0
    with connect() as conn:
        for row in rows:
            holding = import_holding_payload(row)
            conn.execute(
                """
                INSERT INTO holdings (market, symbol, display_name, quantity, total_cost_basis, manual_price, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market, symbol) DO UPDATE SET
                    display_name = COALESCE(excluded.display_name, holdings.display_name),
                    quantity = excluded.quantity,
                    total_cost_basis = excluded.total_cost_basis,
                    manual_price = excluded.manual_price,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    holding["market"],
                    holding["symbol"],
                    holding["display_name"],
                    holding["quantity"],
                    holding["total_cost_basis"],
                    holding["manual_price"],
                    holding["notes"],
                ),
            )
            sync_manual_price(conn, holding)
            imported += 1
    return {"imported": imported, "dashboard": dashboard_payload()}


def import_holding_rows(rows: list[dict[str, Any]]) -> int:
    migrate()
    imported = 0
    with connect() as conn:
        for row in rows:
            holding = import_holding_payload(row)
            conn.execute(
                """
                INSERT INTO holdings (market, symbol, display_name, quantity, total_cost_basis, manual_price, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(market, symbol) DO UPDATE SET
                    display_name = COALESCE(excluded.display_name, holdings.display_name),
                    quantity = excluded.quantity,
                    total_cost_basis = excluded.total_cost_basis,
                    manual_price = excluded.manual_price,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    holding["market"],
                    holding["symbol"],
                    holding["display_name"],
                    holding["quantity"],
                    holding["total_cost_basis"],
                    holding["manual_price"],
                    holding["notes"],
                ),
            )
            sync_manual_price(conn, holding)
            imported += 1
    return imported


def moomoo_cash_amount(cash: dict[str, Any]) -> float | None:
    for key in (
        "cash",
        "cash_balance",
        "cash_bal",
        "available_cash",
        "available_funds",
        "available_funds_cash",
        "withdraw_cash",
        "net_cash",
        "net_cash_power",
    ):
        value = cash.get(key)
        if value not in (None, ""):
            return float(value)
    return None


def latest_fx_map(conn) -> dict[tuple[str, str], dict[str, Any]]:
    rows = rows_to_dicts(
        conn.execute(
            """
            SELECT fx.*
            FROM fx_rates fx
            JOIN (
                SELECT base, quote, MAX(as_of_date || ' ' || fetched_at) AS latest_key
                FROM fx_rates
                GROUP BY base, quote
            ) latest
              ON latest.base = fx.base
             AND latest.quote = fx.quote
             AND latest.latest_key = fx.as_of_date || ' ' || fx.fetched_at
            """
        ).fetchall()
    )
    return {(row["base"], row["quote"]): row for row in rows}


def get_latest_fx_pair(conn, base: str, quote: str) -> dict[str, Any] | None:
    return row_to_dict(
        conn.execute(
            """
            SELECT * FROM fx_rates
            WHERE base = ? AND quote = ?
            ORDER BY as_of_date DESC, fetched_at DESC
            LIMIT 1
            """,
            (base.upper(), quote.upper()),
        ).fetchone()
    )


def ensure_fx_rate(conn, base: str, quote: str) -> dict[str, Any]:
    today = date.today().isoformat()
    base = base.upper()
    quote = quote.upper()
    existing = row_to_dict(
        conn.execute(
            "SELECT * FROM fx_rates WHERE base = ? AND quote = ? AND as_of_date = ?",
            (base, quote, today),
        ).fetchone()
    )
    if existing:
        return existing

    fx = fetch_fx_rate(base, quote)
    conn.execute(
        """
        INSERT OR REPLACE INTO fx_rates (base, quote, rate, as_of_date, provider, fetched_at)
        VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (fx["base"], fx["quote"], fx["rate"], fx["as_of_date"], fx["provider"]),
    )
    return fx


def convert_with_rates(
    amount: float | None,
    from_currency: str,
    to_currency: str,
    rates: dict[tuple[str, str], dict[str, Any]],
) -> float | None:
    if amount is None:
        return None
    source = from_currency.upper()
    target = to_currency.upper()
    if source == target:
        return amount

    direct = rates.get((source, target))
    if direct:
        return amount * direct["rate"]

    inverse = rates.get((target, source))
    if inverse:
        return amount / inverse["rate"]

    source_to_myr = rates.get((source, "MYR"))
    usd_to_myr = rates.get(("USD", "MYR"))
    if target == "USD" and source_to_myr and usd_to_myr:
        return (amount * source_to_myr["rate"]) / usd_to_myr["rate"]
    if source == "USD" and target != "MYR":
        target_to_myr = rates.get((target, "MYR"))
        if usd_to_myr and target_to_myr:
            return (amount * usd_to_myr["rate"]) / target_to_myr["rate"]
    return None


def upsert_cash_balance(conn, source: str, currency: str, amount: float) -> None:
    conn.execute(
        """
        INSERT INTO cash_balances (source, currency, amount, as_of_date, fetched_at)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(source, currency) DO UPDATE SET
            amount = excluded.amount,
            as_of_date = excluded.as_of_date,
            fetched_at = CURRENT_TIMESTAMP
        """,
        (source, currency.upper(), amount, date.today().isoformat()),
    )


def sync_moomoo_prices(conn, positions: list[dict[str, Any]]) -> None:
    for position in positions:
        price = position.get("marketPrice")
        if price is None and position.get("marketValue") is not None and position.get("quantity"):
            price = position["marketValue"] / position["quantity"]
        if price is None:
            continue
        upsert_price(
            conn,
            position["market"],
            position["symbol"],
            {
                "price": price,
                "currency": position.get("currency") or market_currency(position["market"]),
                "as_of_date": date.today().isoformat(),
                "provider": "Moomoo",
                "status": "ok",
                "error": None,
            },
        )


def latest_cash_balances(conn) -> list[dict[str, Any]]:
    return rows_to_dicts(conn.execute("SELECT * FROM cash_balances ORDER BY source, currency").fetchall())


def enrich_moomoo_values(snapshot: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        rates = latest_fx_map(conn)

    enriched = dict(snapshot)
    enriched["fx"] = rates.get(("USD", "MYR"))
    enriched_positions = []
    totals = {
        "positionsMYR": 0.0,
        "positionsUSD": 0.0,
        "cashMYR": None,
        "cashUSD": None,
        "totalMYR": None,
        "totalUSD": None,
    }
    has_position_value = False

    for position in snapshot.get("positions", []):
        enriched_position = dict(position)
        currency = enriched_position.get("currency") or market_currency(enriched_position["market"])
        value = enriched_position.get("marketValue")
        value_myr = convert_with_rates(value, currency, "MYR", rates)
        value_usd = convert_with_rates(value, currency, "USD", rates)
        enriched_position["valueMYR"] = value_myr
        enriched_position["valueUSD"] = value_usd
        if value_myr is not None:
            totals["positionsMYR"] += value_myr
            has_position_value = True
        if value_usd is not None:
            totals["positionsUSD"] += value_usd
            has_position_value = True
        enriched_positions.append(enriched_position)

    cash = dict(snapshot.get("cash") or {})
    cash_amount = moomoo_cash_amount(cash)
    cash_currency = str(cash.get("currency") or cash.get("cash_currency") or "").upper()
    if cash_amount is not None and cash_currency:
        cash["amount"] = cash_amount
        cash["valueMYR"] = convert_with_rates(cash_amount, cash_currency, "MYR", rates)
        cash["valueUSD"] = convert_with_rates(cash_amount, cash_currency, "USD", rates)
        totals["cashMYR"] = cash["valueMYR"]
        totals["cashUSD"] = cash["valueUSD"]

    if has_position_value or totals["cashMYR"] is not None:
        totals["totalMYR"] = (totals["positionsMYR"] if has_position_value else 0) + (totals["cashMYR"] or 0)
    if has_position_value or totals["cashUSD"] is not None:
        totals["totalUSD"] = (totals["positionsUSD"] if has_position_value else 0) + (totals["cashUSD"] or 0)

    enriched["positions"] = enriched_positions
    enriched["cash"] = cash
    enriched["totals"] = totals
    return enriched


def import_moomoo_positions() -> dict[str, Any]:
    raw_snapshot = fetch_moomoo_snapshot()
    with connect() as conn:
        ensure_fx_rate(conn, "USD", "MYR")
        cash = raw_snapshot.get("cash") or {}
        cash_amount = moomoo_cash_amount(cash)
        cash_currency = str(cash.get("currency") or cash.get("cash_currency") or "").upper()
        if cash_amount is not None and cash_currency:
            if cash_currency not in {"MYR", "USD"}:
                ensure_fx_rate(conn, cash_currency, "MYR")
            upsert_cash_balance(conn, "Moomoo", cash_currency, cash_amount)
        sync_moomoo_prices(conn, raw_snapshot.get("positions", []))

    snapshot = enrich_moomoo_values(raw_snapshot)
    imported = import_holding_rows(snapshot["positions"])
    return {
        "imported": imported,
        "cash": snapshot["cash"],
        "positions": snapshot["positions"],
        "skipped": snapshot["skipped"],
        "warnings": snapshot["warnings"],
        "totals": snapshot["totals"],
        "fx": snapshot["fx"],
        "dashboard": dashboard_payload(),
    }


def get_today_price(conn, market: str, symbol: str) -> dict[str, Any] | None:
    return row_to_dict(
        conn.execute(
            """
            SELECT * FROM prices
            WHERE market = ? AND symbol = ?
            ORDER BY as_of_date DESC, fetched_at DESC
            LIMIT 1
            """,
            (market, symbol),
        ).fetchone()
    )


def get_latest_usable_price(conn, market: str, symbol: str) -> dict[str, Any] | None:
    return row_to_dict(
        conn.execute(
            """
            SELECT * FROM prices
            WHERE market = ? AND symbol = ? AND price IS NOT NULL
            ORDER BY as_of_date DESC, fetched_at DESC
            LIMIT 1
            """,
            (market, symbol),
        ).fetchone()
    )


def get_latest_fx(conn) -> dict[str, Any] | None:
    return get_latest_fx_pair(conn, "USD", "MYR")


def get_latest_refresh_attempt(conn) -> dict[str, Any] | None:
    return row_to_dict(
        conn.execute(
            """
            SELECT * FROM refresh_attempts
            ORDER BY attempted_at DESC, id DESC
            LIMIT 1
            """
        ).fetchone()
    )


def provider_label(provider: str | None) -> str:
    if not provider:
        return "Unknown"
    return PROVIDER_LABELS.get(provider, provider)


def display_price(price: dict[str, Any] | None) -> dict[str, Any] | None:
    if price is None:
        return None
    normalized = dict(price)
    normalized["providerLabel"] = provider_label(normalized.get("provider"))
    return normalized


def price_quality(holdings: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(holdings)
    fresh = sum(1 for holding in holdings if holding.get("price") and holding["price"]["status"] == "ok")
    stale = sum(1 for holding in holdings if holding.get("price") and holding["price"]["status"] == "stale")
    unavailable = total - fresh - stale
    if total == 0:
        label = "No holdings"
        status = "empty"
    elif unavailable:
        label = "Some prices unavailable"
        status = "error"
    elif stale:
        label = "Some prices stale"
        status = "stale"
    else:
        label = "All prices fresh"
        status = "ok"
    return {
        "status": status,
        "label": label,
        "total": total,
        "fresh": fresh,
        "stale": stale,
        "unavailable": unavailable,
    }


def fx_quality(fx: dict[str, Any] | None) -> dict[str, Any]:
    if not fx:
        return {"status": "error", "label": "FX unavailable"}
    if fx["as_of_date"] != date.today().isoformat():
        return {"status": "stale", "label": "FX stale"}
    return {"status": "ok", "label": "FX fresh"}


def upsert_price(conn, market: str, symbol: str, price_data: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO prices (market, symbol, price, currency, as_of_date, provider, status, error, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(market, symbol, as_of_date) DO UPDATE SET
            price = excluded.price,
            currency = excluded.currency,
            provider = excluded.provider,
            status = excluded.status,
            error = excluded.error,
            fetched_at = CURRENT_TIMESTAMP
        """,
        (
            market,
            symbol,
            price_data.get("price"),
            price_data.get("currency", market_currency(market)),
            price_data.get("as_of_date", date.today().isoformat()),
            price_data.get("provider", "manual"),
            price_data.get("status", "ok"),
            price_data.get("error"),
        ),
    )


def sync_manual_price(conn, holding: dict[str, Any]) -> None:
    if holding["manual_price"] is None:
        conn.execute(
            """
            DELETE FROM prices
            WHERE market = ? AND symbol = ? AND provider IN ('Manual', 'Manual override')
            """,
            (holding["market"], holding["symbol"]),
        )
        return
    upsert_price(
        conn,
        holding["market"],
        holding["symbol"],
        {
            "price": holding["manual_price"],
            "currency": market_currency(holding["market"]),
            "as_of_date": date.today().isoformat(),
            "provider": "Manual",
            "status": "ok",
            "error": None,
        },
    )


def allocation_item(label: str, value_myr: float | None, value_usd: float | None, total_myr: float) -> dict[str, Any]:
    value_myr = value_myr or 0.0
    value_usd = value_usd or 0.0
    return {
        "label": label,
        "valueMYR": value_myr,
        "valueUSD": value_usd,
        "percent": (value_myr / total_myr * 100) if total_myr > 0 else 0.0,
    }


def allocation_summary(holdings: list[dict[str, Any]], cash: dict[str, Any], summary: dict[str, Any]) -> dict[str, Any]:
    market_total = summary["marketValueMYR"]
    net_total = summary["valueMYR"]
    by_market: dict[str, dict[str, float]] = {}
    by_currency: dict[str, dict[str, float]] = {}
    by_holding = []

    for holding in holdings:
        value_myr = holding.get("valueMYR") or 0.0
        value_usd = holding.get("valueUSD") or 0.0
        market = holding["market"]
        currency = holding["currency"]
        by_market.setdefault(market, {"valueMYR": 0.0, "valueUSD": 0.0})
        by_currency.setdefault(currency, {"valueMYR": 0.0, "valueUSD": 0.0})
        by_market[market]["valueMYR"] += value_myr
        by_market[market]["valueUSD"] += value_usd
        by_currency[currency]["valueMYR"] += value_myr
        by_currency[currency]["valueUSD"] += value_usd
        by_holding.append(
            allocation_item(
                holding.get("displayTicker") or holding["symbol"],
                value_myr,
                value_usd,
                market_total,
            )
        )

    cash_value_myr = cash.get("valueMYR") or 0.0
    cash_value_usd = cash.get("valueUSD") or 0.0
    for balance in cash.get("balances", []):
        currency = balance["currency"]
        by_currency.setdefault(currency, {"valueMYR": 0.0, "valueUSD": 0.0})
        by_currency[currency]["valueMYR"] += balance.get("valueMYR") or 0.0
        by_currency[currency]["valueUSD"] += balance.get("valueUSD") or 0.0

    by_holding.sort(key=lambda item: item["valueMYR"], reverse=True)
    return {
        "market": [
            allocation_item(label, values["valueMYR"], values["valueUSD"], market_total)
            for label, values in sorted(by_market.items())
        ],
        "currency": [
            allocation_item(label, values["valueMYR"], values["valueUSD"], net_total)
            for label, values in sorted(by_currency.items())
        ],
        "holding": by_holding,
        "netAssets": [
            allocation_item("Stocks", summary["marketValueMYR"], summary["marketValueUSD"], net_total),
            allocation_item("Cash", cash_value_myr, cash_value_usd, net_total),
        ],
    }


def dashboard_payload() -> dict[str, Any]:
    migrate()
    with connect() as conn:
        holdings = rows_to_dicts(
            conn.execute("SELECT * FROM holdings ORDER BY market, symbol").fetchall()
        )
        fx = get_latest_fx(conn)
        rates = latest_fx_map(conn)
        cash_balances = latest_cash_balances(conn)
        last_attempt = get_latest_refresh_attempt(conn)
        usd_to_myr = fx["rate"] if fx else None
        enriched = []
        summary = {
            "valueMYR": 0.0,
            "valueUSD": 0.0,
            "marketValueMYR": 0.0,
            "marketValueUSD": 0.0,
            "costMYR": 0.0,
            "costUSD": 0.0,
            "gainMYR": 0.0,
            "gainUSD": 0.0,
        }
        last_refresh = None

        for holding in holdings:
            price = display_price(get_today_price(conn, holding["market"], holding["symbol"]))
            latest_price = price["price"] if price and price["status"] in {"ok", "stale"} else None
            currency = market_currency(holding["market"])
            math = position_math(holding["quantity"], holding["total_cost_basis"], latest_price)
            value_myr = convert_amount(math.market_value, currency, "MYR", usd_to_myr)
            value_usd = convert_amount(math.market_value, currency, "USD", usd_to_myr)
            cost_myr = convert_amount(holding["total_cost_basis"], currency, "MYR", usd_to_myr)
            cost_usd = convert_amount(holding["total_cost_basis"], currency, "USD", usd_to_myr)
            gain_myr = convert_amount(math.gain_loss, currency, "MYR", usd_to_myr)
            gain_usd = convert_amount(math.gain_loss, currency, "USD", usd_to_myr)

            for key, amount in (
                ("valueMYR", value_myr),
                ("valueUSD", value_usd),
                ("marketValueMYR", value_myr),
                ("marketValueUSD", value_usd),
                ("costMYR", cost_myr),
                ("costUSD", cost_usd),
                ("gainMYR", gain_myr),
                ("gainUSD", gain_usd),
            ):
                if amount is not None:
                    summary[key] += amount

            if price:
                last_refresh = max(last_refresh or price["fetched_at"], price["fetched_at"])

            enriched.append(
                {
                    "id": holding["id"],
                    "market": holding["market"],
                    "symbol": holding["symbol"],
                    "displayTicker": display_ticker(
                        holding["market"],
                        holding["symbol"],
                        holding.get("display_name"),
                    ),
                    "displaySymbol": display_symbol(holding["market"], holding["symbol"]),
                    "quoteSymbol": quote_symbol(holding["market"], holding["symbol"]),
                    "currency": currency,
                    "quantity": holding["quantity"],
                    "totalCostBasis": holding["total_cost_basis"],
                    "averageCost": math.average_cost,
                    "manualPrice": holding["manual_price"],
                    "latestPrice": latest_price,
                    "marketValueLocal": math.market_value,
                    "gainLossLocal": math.gain_loss,
                    "gainLossPercent": pct(math.gain_loss_percent),
                    "valueMYR": value_myr,
                    "valueUSD": value_usd,
                    "costMYR": cost_myr,
                    "costUSD": cost_usd,
                    "gainMYR": gain_myr,
                    "gainUSD": gain_usd,
                    "notes": holding["notes"],
                    "price": price,
                }
            )

        cash_summary = {
            "valueMYR": 0.0,
            "valueUSD": 0.0,
            "balances": [],
        }
        for cash in cash_balances:
            value_myr = convert_with_rates(cash["amount"], cash["currency"], "MYR", rates)
            value_usd = convert_with_rates(cash["amount"], cash["currency"], "USD", rates)
            if value_myr is not None:
                summary["valueMYR"] += value_myr
                cash_summary["valueMYR"] += value_myr
            if value_usd is not None:
                summary["valueUSD"] += value_usd
                cash_summary["valueUSD"] += value_usd
            cash_summary["balances"].append(
                {
                    **cash,
                    "valueMYR": value_myr,
                    "valueUSD": value_usd,
                }
            )

        summary["gainLossPercent"] = (
            (summary["gainMYR"] / summary["costMYR"]) * 100 if summary["costMYR"] > 0 else None
        )
        allocations = allocation_summary(enriched, cash_summary, summary)
        return {
            "holdings": enriched,
            "summary": summary,
            "allocations": allocations,
            "cash": cash_summary,
            "quality": {
                "prices": price_quality(enriched),
                "fx": fx_quality(fx),
            },
            "fx": fx,
            "lastRefresh": last_refresh,
            "lastRefreshAttempt": last_attempt,
            "providerNote": "Refresh imports positions and cash from Moomoo OpenD. Daily FX uses Frankfurter.",
        }


def stale_price_data(conn, holding: dict[str, Any], provider: str, error: str) -> dict[str, Any]:
    cached = get_latest_usable_price(conn, holding["market"], holding["symbol"])
    return {
        "price": cached["price"] if cached else None,
        "currency": cached["currency"] if cached else market_currency(holding["market"]),
        "as_of_date": cached["as_of_date"] if cached else date.today().isoformat(),
        "provider": cached["provider"] if cached else provider,
        "status": "stale" if cached else "error",
        "error": f"Not refreshed: {error}",
    }


def empty_refresh_result(provider: str) -> dict[str, Any]:
    return {
        "provider": provider,
        "targeted": 0,
        "refreshed": 0,
        "stale": 0,
        "failed": 0,
        "errors": [],
    }


def apply_quote_refresh(conn, holdings: list[dict[str, Any]], provider: str, fetcher, no_quote_error: str) -> dict[str, Any]:
    result = empty_refresh_result(provider)
    result["targeted"] = len(holdings)
    if not holdings:
        return result

    try:
        fetched = fetcher(holdings)
    except ProviderError as exc:
        result["errors"].append(f"{provider}: {exc}")
        for holding in holdings:
            price_data = stale_price_data(conn, holding, provider, str(exc))
            upsert_price(
                conn,
                holding["market"],
                holding["symbol"],
                price_data,
            )
            if price_data["status"] == "stale":
                result["stale"] += 1
            else:
                result["failed"] += 1
        return result

    for holding in holdings:
        key = (holding["market"], holding["symbol"])
        if key in fetched:
            quote = fetched[key]
            upsert_price(conn, holding["market"], holding["symbol"], quote)
            if quote.get("name"):
                conn.execute(
                    """
                    UPDATE holdings
                    SET display_name = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE market = ? AND symbol = ?
                    """,
                    (quote["name"], holding["market"], holding["symbol"]),
                )
            result["refreshed"] += 1
        else:
            price_data = stale_price_data(conn, holding, provider, no_quote_error)
            upsert_price(
                conn,
                holding["market"],
                holding["symbol"],
                price_data,
            )
            if price_data["status"] == "stale":
                result["stale"] += 1
            else:
                result["failed"] += 1

    return result


def combine_refresh_results(results: list[dict[str, Any]], errors: list[str]) -> dict[str, Any]:
    summary = {
        "refreshed": sum(result["refreshed"] for result in results),
        "stale": sum(result["stale"] for result in results),
        "failed": sum(result["failed"] for result in results),
        "targeted": sum(result["targeted"] for result in results),
        "providers": results,
    }
    summary["ok"] = not errors and summary["failed"] == 0
    return summary


def refresh_prices() -> dict[str, Any]:
    migrate()
    today = date.today().isoformat()
    errors = []
    provider_results = []
    with connect() as conn:
        holdings = rows_to_dicts(conn.execute("SELECT * FROM holdings ORDER BY market, symbol").fetchall())
        for holding in holdings:
            if holding["manual_price"] is not None:
                upsert_price(
                    conn,
                    holding["market"],
                    holding["symbol"],
                    {
                        "price": holding["manual_price"],
                        "currency": market_currency(holding["market"]),
                        "as_of_date": today,
                        "provider": "Manual",
                        "status": "ok",
                    },
                )

        us_holdings = [holding for holding in holdings if holding["market"] == "US"]
        my_holdings = [holding for holding in holdings if holding["market"] == "MY"]
        provider_results.append(
            apply_quote_refresh(
                conn,
                us_holdings,
                "Alpaca",
                fetch_alpaca_quotes,
                "No Alpaca quote returned.",
            )
        )
        provider_results.append(
            apply_quote_refresh(
                conn,
                my_holdings,
                "Yahoo",
                fetch_yahoo_quotes,
                "No Yahoo quote returned.",
            )
        )
        for result in provider_results:
            errors.extend(result["errors"])

        existing_fx = row_to_dict(
            conn.execute(
                "SELECT * FROM fx_rates WHERE base = 'USD' AND quote = 'MYR' AND as_of_date = ?",
                (today,),
            ).fetchone()
        )
        if not existing_fx:
            try:
                fx = fetch_usd_myr_rate()
                conn.execute(
                    """
                    INSERT OR REPLACE INTO fx_rates (base, quote, rate, as_of_date, provider, fetched_at)
                    VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (fx["base"], fx["quote"], fx["rate"], fx["as_of_date"], fx["provider"]),
                )
            except ProviderError as exc:
                errors.append(str(exc))

        refresh_summary = combine_refresh_results(provider_results, errors)
        conn.execute(
            """
            INSERT INTO refresh_attempts
                (status, refreshed_count, stale_count, failed_count, message)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "ok" if refresh_summary["ok"] else "error",
                refresh_summary["refreshed"],
                refresh_summary["stale"],
                refresh_summary["failed"],
                "\n".join(errors) if errors else None,
            ),
        )

    return {
        "ok": refresh_summary["ok"],
        "errors": errors,
        "refreshSummary": refresh_summary,
        "dashboard": dashboard_payload(),
    }


class Handler(SimpleHTTPRequestHandler):
    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        if self.path.startswith("/api/"):
            error_response(self, code, message or HTTPStatus(code).phrase)
            return
        super().send_error(code, message, explain)

    def translate_path(self, path: str) -> str:
        if path.startswith("/api/"):
            return str(STATIC_ROOT / "index.html")
        if path == "/":
            return str(STATIC_ROOT / "index.html")
        return str(STATIC_ROOT / path.lstrip("/"))

    def do_GET(self) -> None:
        if self.path.startswith("/api/dashboard"):
            json_response(self, HTTPStatus.OK, dashboard_payload())
            return
        if self.path.startswith("/api/moomoo/status"):
            json_response(self, HTTPStatus.OK, moomoo_status())
            return
        if self.path.startswith("/api/export"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            format_name = query.get("format", ["json"])[0].lower()
            if format_name not in {"json", "csv"}:
                error_response(self, HTTPStatus.BAD_REQUEST, "Export format must be json or csv")
                return
            content_type = "text/csv" if format_name == "csv" else "application/json"
            file_response(
                self,
                content_type,
                f"financial-dashboard-holdings.{format_name}",
                export_holdings(format_name),
            )
            return
        super().do_GET()

    def do_POST(self) -> None:
        migrate()
        try:
            if self.path == "/api/holdings":
                payload = validate_holding(read_json(self))
                with connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO holdings (market, symbol, display_name, quantity, total_cost_basis, manual_price, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            payload["market"],
                            payload["symbol"],
                            payload["display_name"],
                            payload["quantity"],
                            payload["total_cost_basis"],
                            payload["manual_price"],
                            payload["notes"],
                        ),
                    )
                    sync_manual_price(conn, payload)
                json_response(self, HTTPStatus.CREATED, dashboard_payload())
                return
            if self.path == "/api/refresh":
                json_response(self, HTTPStatus.OK, refresh_prices())
                return
            if self.path == "/api/moomoo/import":
                json_response(self, HTTPStatus.OK, import_moomoo_positions())
                return
            if self.path.startswith("/api/import"):
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                format_name = query.get("format", ["json"])[0].lower()
                if format_name not in {"json", "csv"}:
                    error_response(self, HTTPStatus.BAD_REQUEST, "Import format must be json or csv")
                    return
                json_response(self, HTTPStatus.OK, import_holdings(read_text(self), format_name))
                return
        except sqlite3.IntegrityError as exc:  # type: ignore[name-defined]
            if "holdings.market, holdings.symbol" in str(exc):
                error_response(self, HTTPStatus.BAD_REQUEST, "That holding already exists. Edit the existing row instead.")
            else:
                error_response(self, HTTPStatus.BAD_REQUEST, str(exc))
            return
        except ValueError as exc:
            error_response(self, HTTPStatus.BAD_REQUEST, str(exc))
            return
        except MoomooError as exc:
            error_response(self, HTTPStatus.BAD_REQUEST, str(exc))
            return
        error_response(self, HTTPStatus.NOT_FOUND, "Not found")

    def do_PUT(self) -> None:
        migrate()
        try:
            if self.path.startswith("/api/holdings/"):
                holding_id = int(self.path.rsplit("/", 1)[-1])
                payload = validate_holding(read_json(self))
                with connect() as conn:
                    conn.execute(
                        """
                        UPDATE holdings
                        SET market = ?, symbol = ?, display_name = COALESCE(?, display_name), quantity = ?, total_cost_basis = ?,
                            manual_price = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (
                            payload["market"],
                            payload["symbol"],
                            payload["display_name"],
                            payload["quantity"],
                            payload["total_cost_basis"],
                            payload["manual_price"],
                            payload["notes"],
                            holding_id,
                        ),
                    )
                    sync_manual_price(conn, payload)
                json_response(self, HTTPStatus.OK, dashboard_payload())
                return
        except ValueError as exc:
            error_response(self, HTTPStatus.BAD_REQUEST, str(exc))
            return
        error_response(self, HTTPStatus.NOT_FOUND, "Not found")

    def do_DELETE(self) -> None:
        migrate()
        if self.path.startswith("/api/holdings/"):
            holding_id = int(self.path.rsplit("/", 1)[-1])
            with connect() as conn:
                conn.execute("DELETE FROM holdings WHERE id = ?", (holding_id,))
            json_response(self, HTTPStatus.OK, dashboard_payload())
            return
        error_response(self, HTTPStatus.NOT_FOUND, "Not found")


def run(host: str = "127.0.0.1", port: int = 8765) -> None:
    migrate()
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Financial dashboard running at http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    run(args.host, args.port)
