# Covered Call Finder

Enter a stock ticker and a minimum probability, get call options to sell that have at least that
modeled chance of expiring out of the money.

**Stack:** FastAPI + a single static HTML page. Market data from the Alpaca Market Data API
(free plan: IEX stock prices, delayed "indicative" option quotes), with `yfinance` as a local fallback.
Probability is Black-Scholes risk-neutral `N(-d2)` using each contract's implied volatility.
It is a model estimate, not a guarantee, and not financial advice.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
# open http://127.0.0.1:8000
```

### Market data credentials

The app reads Alpaca API keys from environment variables, never from files in the repo:

| Variable | Value |
|----------|-------|
| `APCA-API-KEY-ID` | Alpaca API key ID |
| `APCA-API-SECRET-KEY` | Alpaca API secret key |

Most shells can't `export` names containing `-`, so locally use the underscore spelling,
which the app also accepts:

```bash
export APCA_API_KEY_ID=...
export APCA_API_SECRET_KEY=...
```

Without credentials the app falls back to `yfinance`, which works from a home connection but is
rate-limited on cloud hosts. Never commit keys; `.env` and `.env.*` are git-ignored.

### Caching

Market data (spot + option chain per ticker and window) is cached in memory for
`CACHE_TTL_SECONDS` (default `300`, i.e. 5 minutes; `0` disables caching). Set it as an
environment variable or in `.env`. Changing the probability target re-filters cached data
without another API call. The cache is per process: if the app runs on several instances,
move it to a shared store such as Render Key Value. API responses include `data_as_of`
and `cached`, and the UI shows when the data was last received.

## Test

```bash
pytest
```

## Layout

| Path | Purpose |
|------|---------|
| `app/analysis.py` | Pure probability + filtering logic (add new algorithms here) |
| `app/data.py` | `OptionsProvider` protocol, Alpaca and yfinance implementations (swap/cache/store here) |
| `app/cache.py` | In-memory TTL cache for market data |
| `app/main.py` | FastAPI routes, input validation, error mapping |
| `app/static/index.html` | The UI |
| `tests/` | Unit tests plus API tests with a fake provider (no network) |

## Deploy (Render)

1. Push this repo to GitHub.
2. In Render: New > Blueprint, pick the repo. `render.yaml` configures everything.
3. Deploys run only after the GitHub Actions workflow passes (`autoDeployTrigger: checksPass`).
4. Set `APCA-API-KEY-ID` and `APCA-API-SECRET-KEY` in the service's Environment settings
   (Render prompts for them because `render.yaml` marks them `sync: false`).
