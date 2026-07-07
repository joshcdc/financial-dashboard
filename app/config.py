from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"


@dataclass(frozen=True)
class AlpacaConfig:
    api_key_id: str | None
    api_secret_key: str | None
    data_feed: str

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key_id and self.api_secret_key)


@dataclass(frozen=True)
class MoomooConfig:
    host: str
    port: int
    trd_env: str
    trd_markets: tuple[str, ...]
    account_id: int | None


def load_env_file(path: Path = ENV_PATH) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def alpaca_config() -> AlpacaConfig:
    file_values = load_env_file()
    return AlpacaConfig(
        api_key_id=os.environ.get("ALPACA_API_KEY_ID") or file_values.get("ALPACA_API_KEY_ID"),
        api_secret_key=os.environ.get("ALPACA_API_SECRET_KEY") or file_values.get("ALPACA_API_SECRET_KEY"),
        data_feed=os.environ.get("ALPACA_DATA_FEED") or file_values.get("ALPACA_DATA_FEED") or "iex",
    )


def moomoo_config() -> MoomooConfig:
    file_values = load_env_file()
    account_raw = os.environ.get("MOOMOO_ACCOUNT_ID") or file_values.get("MOOMOO_ACCOUNT_ID")
    markets_raw = os.environ.get("MOOMOO_TRD_MARKETS") or file_values.get("MOOMOO_TRD_MARKETS") or "US,MY"
    return MoomooConfig(
        host=os.environ.get("MOOMOO_OPEND_HOST") or file_values.get("MOOMOO_OPEND_HOST") or "127.0.0.1",
        port=int(os.environ.get("MOOMOO_OPEND_PORT") or file_values.get("MOOMOO_OPEND_PORT") or "11111"),
        trd_env=os.environ.get("MOOMOO_TRD_ENV") or file_values.get("MOOMOO_TRD_ENV") or "REAL",
        trd_markets=tuple(market.strip().upper() for market in markets_raw.split(",") if market.strip()),
        account_id=int(account_raw) if account_raw else None,
    )
