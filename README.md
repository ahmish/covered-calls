# Covered Call Finder

Enter a stock ticker and a minimum probability, get call options to sell that have at least that
modeled chance of expiring out of the money.

**Stack:** FastAPI + a single static HTML page. Data from `yfinance` (prototype-grade).
Probability is Black-Scholes risk-neutral `N(-d2)` using each contract's implied volatility.
It is a model estimate, not a guarantee, and not financial advice.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
# open http://127.0.0.1:8000
```

## Test

```bash
pytest
```

## Layout

| Path | Purpose |
|------|---------|
| `app/analysis.py` | Pure probability + filtering logic (add new algorithms here) |
| `app/data.py` | `OptionsProvider` protocol and the yfinance implementation (swap/cache/store here) |
| `app/main.py` | FastAPI routes, input validation, error mapping |
| `app/static/index.html` | The UI |
| `tests/` | Unit tests plus API tests with a fake provider (no network) |

## Deploy (Render)

1. Push this repo to GitHub.
2. In Render: New > Blueprint, pick the repo. `render.yaml` configures everything.
3. Deploys run only after the GitHub Actions workflow passes (`autoDeployTrigger: checksPass`).
