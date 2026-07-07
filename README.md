# Financial Dashboard

A private, local-first browser dashboard for US and Malaysian stock holdings.

## Run

```powershell
.\run.cmd
```

Then open:

```text
http://127.0.0.1:8765
```

`run.ps1` stops any old listener on port `8765`, then starts this dashboard in the current command window.

To stop the dashboard, press `Ctrl+C` in the running window or run:

```powershell
.\stop.cmd
```

The app stores holdings and cached market data in `data/dashboard.sqlite`.

## What It Tracks

- US stocks as `US.AAPL`, quoted as `AAPL`.
- Malaysian stocks as `MY.5296`, quoted as `5296.KL`.
- Quantity and average cost/share input per holding.
- Total cost basis is calculated and stored automatically.
- Average cost, latest price, market value, and unrealized gain/loss.
- Portfolio totals in MYR first, with USD shown alongside.

## Data Sources

- Holdings and cash refresh from locally running Moomoo OpenD through the Moomoo Python API.
- USD/MYR FX: Frankfurter daily FX API.
- Manual latest price: optional per holding and used as fallback when no provider price is available.
- Holdings can be exported or imported as JSON or CSV.

Quote and FX data are cached by date. The app is read-only for investing: it has no buy, sell, transfer, broker login, or order-placement features.

## Moomoo Refresh Setup

Install the Moomoo Python API package in the same Python environment used to run the dashboard. The package name is `moomoo-api`, and the app imports it as `moomoo`.

```powershell
python -m pip install moomoo-api
```

Copy `.env.example` to `.env`, then adjust these only if your setup differs:

```text
MOOMOO_OPEND_HOST=127.0.0.1
MOOMOO_OPEND_PORT=11111
MOOMOO_TRD_ENV=REAL
MOOMOO_TRD_MARKETS=US,MY
MOOMOO_ACCOUNT_ID=
```

Start Moomoo OpenD, log in, then run the dashboard and click `Refresh`. Refresh updates existing holdings by market and symbol, stores the latest Moomoo cash balance, refreshes needed FX such as HKD/MYR, and does not place orders.

## Test

```powershell
python -m unittest discover -s tests
```
