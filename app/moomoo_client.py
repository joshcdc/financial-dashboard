from __future__ import annotations

import importlib
import socket
from typing import Any

from app.config import MoomooConfig, moomoo_config


class MoomooError(RuntimeError):
    pass


class MoomooSdkMissing(MoomooError):
    pass


OPEND_CONNECT_TIMEOUT_SECONDS = 2.0


def load_sdk():
    try:
        return importlib.import_module("moomoo")
    except ImportError as exc:
        raise MoomooSdkMissing("Moomoo Python API is not installed. Install it with: python -m pip install moomoo-api") from exc


def sdk_constant(sdk, group_name: str, value: str):
    group = getattr(sdk, group_name, None)
    if group is None:
        return value
    return getattr(group, value, value)


def ensure_opend_reachable(config: MoomooConfig) -> None:
    try:
        with socket.create_connection((config.host, config.port), timeout=OPEND_CONNECT_TIMEOUT_SECONDS):
            return
    except OSError as exc:
        raise MoomooError(f"Could not connect to Moomoo OpenD at {config.host}:{config.port}: {exc}") from exc


def normalize_records(data: Any) -> list[dict[str, Any]]:
    if data is None:
        return []
    if hasattr(data, "to_dict"):
        return data.to_dict("records")
    if isinstance(data, list):
        return [dict(item) for item in data]
    if isinstance(data, dict):
        return [data]
    return []


def call_query(context, method_name: str, config: MoomooConfig, trd_env) -> list[dict[str, Any]]:
    method = getattr(context, method_name)
    kwargs = {"trd_env": trd_env}
    if config.account_id is not None:
        kwargs["acc_id"] = config.account_id
    try:
        ret, data = method(**kwargs)
    except TypeError:
        ret, data = method()
    except Exception as exc:
        raise MoomooError(f"{method_name} failed: {exc}") from exc

    if ret != 0:
        raise MoomooError(str(data))
    return normalize_records(data)


def create_trade_context(sdk, config: MoomooConfig, market: str):
    ensure_opend_reachable(config)
    trade_markets = getattr(sdk, "TrdMarket", None)
    if trade_markets is not None and not hasattr(trade_markets, market):
        raise MoomooError(f"Moomoo SDK does not expose trade market {market}. Remove it from MOOMOO_TRD_MARKETS if OpenD does not support it.")
    market_value = sdk_constant(sdk, "TrdMarket", market)
    try:
        return sdk.OpenSecTradeContext(filter_trdmarket=market_value, host=config.host, port=config.port)
    except TypeError:
        try:
            return sdk.OpenSecTradeContext(host=config.host, port=config.port)
        except Exception as exc:
            raise MoomooError(f"Could not connect to Moomoo OpenD at {config.host}:{config.port}: {exc}") from exc
    except Exception as exc:
        raise MoomooError(f"Could not connect to Moomoo OpenD at {config.host}:{config.port}: {exc}") from exc


def close_context(context) -> None:
    close = getattr(context, "close", None)
    if close:
        close()


def numeric_value(row: dict[str, Any], keys: tuple[str, ...], default: float | None = None) -> float | None:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return float(value)
    return default


def clean_symbol(raw_code: str) -> tuple[str | None, str | None]:
    code = raw_code.upper().strip()
    parts = code.split(".")
    if len(parts) == 2 and parts[0] in {"US", "MY"}:
        return parts[0], parts[1]
    if len(parts) == 2 and parts[1] in {"US", "MY", "KL", "KLS"}:
        market = "MY" if parts[1] in {"MY", "KL", "KLS"} else "US"
        return market, parts[0]
    if code.isdigit():
        return "MY", code
    if code:
        return "US", code
    return None, None


def map_position(row: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    raw_code = str(row.get("code") or row.get("stock_code") or row.get("symbol") or "")
    market, symbol = clean_symbol(raw_code)
    if market not in {"US", "MY"} or not symbol:
        return None, f"Skipped unsupported Moomoo symbol: {raw_code or 'unknown'}"

    quantity = numeric_value(row, ("qty", "quantity", "position", "position_qty"), 0)
    average_cost = numeric_value(row, ("cost_price", "average_cost", "avg_cost", "avg_price", "cost"), 0)
    market_price = numeric_value(row, ("nominal_price", "current_price", "market_price", "last_price", "price"))
    market_value = numeric_value(row, ("market_val", "market_value", "current_market_val", "value"))
    if market_value is None and market_price is not None and quantity is not None:
        market_value = quantity * market_price
    if quantity is None or quantity <= 0:
        return None, f"Skipped {raw_code}: quantity is empty or zero."
    if average_cost is None or average_cost < 0:
        return None, f"Skipped {raw_code}: average cost is unavailable."

    return {
        "market": market,
        "symbol": symbol,
        "displayName": str(row.get("stock_name") or row.get("name") or row.get("security_name") or "").strip() or None,
        "quantity": quantity,
        "averageCost": average_cost,
        "totalCostBasis": quantity * average_cost,
        "marketPrice": market_price,
        "marketValue": market_value,
        "currency": "USD" if market == "US" else "MYR",
        "manualPrice": None,
        "notes": "Imported from Moomoo",
        "source": "Moomoo",
        "rawCode": raw_code,
    }, None


def cash_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    row = rows[0] if rows else {}
    keys = (
        "cash",
        "cash_balance",
        "cash_bal",
        "available_cash",
        "available_funds",
        "available_funds_cash",
        "withdraw_cash",
        "market_val",
        "total_assets",
        "net_cash",
        "net_cash_power",
        "currency",
        "cash_currency",
        "power",
    )
    return {key: row.get(key) for key in keys if key in row}


def dedupe_positions(positions: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    skipped = []
    for position in positions:
        key = (position["market"], position["symbol"])
        if key in deduped:
            skipped.append(f"Skipped duplicate Moomoo position: {position['market']}.{position['symbol']}")
            continue
        deduped[key] = position
    return list(deduped.values()), skipped


def fetch_moomoo_snapshot(config: MoomooConfig | None = None, sdk=None) -> dict[str, Any]:
    config = config or moomoo_config()
    sdk = sdk or load_sdk()
    trd_env = sdk_constant(sdk, "TrdEnv", config.trd_env)
    positions: list[dict[str, Any]] = []
    account_rows: list[dict[str, Any]] = []
    warnings: list[str] = []

    for market in config.trd_markets:
        context = None
        try:
            context = create_trade_context(sdk, config, market)
            if not account_rows:
                account_rows = call_query(context, "accinfo_query", config, trd_env)
            positions.extend(call_query(context, "position_list_query", config, trd_env))
        except MoomooError as exc:
            warnings.append(f"{market}: {exc}")
        finally:
            if context:
                close_context(context)

    mapped = []
    skipped = []
    for row in positions:
        holding, warning = map_position(row)
        if holding:
            mapped.append(holding)
        if warning:
            skipped.append(warning)
    mapped, duplicate_warnings = dedupe_positions(mapped)
    skipped.extend(duplicate_warnings)

    return {
        "ok": bool(mapped) or not warnings,
        "config": {
            "host": config.host,
            "port": config.port,
            "trdEnv": config.trd_env,
            "trdMarkets": list(config.trd_markets),
            "accountId": config.account_id,
        },
        "cash": cash_summary(account_rows),
        "positions": mapped,
        "rawPositionCount": len(positions),
        "skipped": skipped,
        "warnings": warnings,
    }


def moomoo_status(config: MoomooConfig | None = None, sdk=None) -> dict[str, Any]:
    config = config or moomoo_config()
    try:
        sdk = sdk or load_sdk()
        context = create_trade_context(sdk, config, config.trd_markets[0] if config.trd_markets else "US")
        close_context(context)
        return {"ok": True, "message": "Moomoo OpenD is reachable.", "config": {"host": config.host, "port": config.port}}
    except MoomooError as exc:
        return {"ok": False, "message": str(exc), "config": {"host": config.host, "port": config.port}}
