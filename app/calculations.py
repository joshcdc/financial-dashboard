from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Market = Literal["US", "MY"]


@dataclass(frozen=True)
class PositionMath:
    average_cost: float | None
    market_value: float | None
    gain_loss: float | None
    gain_loss_percent: float | None


def display_symbol(market: str, symbol: str) -> str:
    return f"{market.upper()}.{symbol.upper()}"


def quote_symbol(market: str, symbol: str) -> str:
    cleaned = symbol.upper().strip()
    if market.upper() == "MY":
        return f"{cleaned}.KL"
    return cleaned


def market_currency(market: str) -> str:
    return "USD" if market.upper() == "US" else "MYR"


def position_math(quantity: float, total_cost_basis: float, latest_price: float | None) -> PositionMath:
    average_cost = total_cost_basis / quantity if quantity > 0 else None
    market_value = quantity * latest_price if quantity > 0 and latest_price is not None else None
    gain_loss = market_value - total_cost_basis if market_value is not None else None
    gain_loss_percent = gain_loss / total_cost_basis if gain_loss is not None and total_cost_basis > 0 else None
    return PositionMath(average_cost, market_value, gain_loss, gain_loss_percent)


def convert_amount(amount: float | None, from_currency: str, to_currency: str, usd_to_myr: float | None) -> float | None:
    if amount is None:
        return None
    source = from_currency.upper()
    target = to_currency.upper()
    if source == target:
        return amount
    if usd_to_myr is None or usd_to_myr <= 0:
        return None
    if source == "USD" and target == "MYR":
        return amount * usd_to_myr
    if source == "MYR" and target == "USD":
        return amount / usd_to_myr
    return None


def pct(value: float | None) -> float | None:
    return value * 100 if value is not None else None
