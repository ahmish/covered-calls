from __future__ import annotations

import logging
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.analysis import Candidate, best_per_expiration, find_candidates
from app.data import (
    AlpacaProvider,
    OptionsProvider,
    ProviderError,
    TickerNotFound,
    YFinanceProvider,
    alpaca_credentials,
)

log = logging.getLogger("uvicorn.error")

STATIC_DIR = Path(__file__).parent / "static"
TICKER_RE = re.compile(r"^[A-Za-z][A-Za-z.\-]{0,9}$")

app = FastAPI(title="Covered Call Finder")

# US options expire on the New York calendar. Servers usually run in UTC, which rolls
# over to "tomorrow" at 7-8pm Eastern and would drop that day's expiration early.
MARKET_TZ = ZoneInfo("America/New_York")


def market_today(now: datetime | None = None) -> date:
    """Today's date on the US market calendar, regardless of the server's timezone."""
    return (now or datetime.now(MARKET_TZ)).astimezone(MARKET_TZ).date()


@lru_cache(maxsize=1)
def get_provider() -> OptionsProvider:
    # Built once so the HTTP client (and its connection pool) is reused.
    creds = alpaca_credentials()
    if creds:
        log.info("Market data provider: Alpaca")
        return AlpacaProvider(*creds)
    log.warning("Alpaca credentials not set; falling back to yfinance (unreliable on cloud hosts)")
    return YFinanceProvider()


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


# Plain `def` (not async): FastAPI runs it in a threadpool, which is right for
# blocking network calls to the data provider.
@app.get("/api/recommendations")
def recommendations(
    ticker: str,
    min_prob: float = Query(90.0, ge=50.0, le=99.0, description="Min % chance of expiring OTM"),
    max_days: int = Query(30, ge=1, le=365, description="Look-ahead window in days"),
    provider: OptionsProvider = Depends(get_provider),
) -> dict:
    ticker = ticker.strip().upper()
    if not TICKER_RE.match(ticker):
        raise HTTPException(status_code=422, detail="Invalid ticker symbol")

    today = market_today()
    try:
        spot = provider.get_spot(ticker)
        contracts = provider.get_calls(ticker, today, max_days)
    except TickerNotFound:
        raise HTTPException(status_code=404, detail=f"No options data found for {ticker}")
    except ProviderError as exc:
        log.warning("Provider error for %s: %s", ticker, exc)
        raise HTTPException(status_code=502, detail="Market data provider error, try again shortly")

    candidates = find_candidates(spot, contracts, min_prob / 100.0, today)
    return {
        "ticker": ticker,
        "spot": spot,
        "min_prob": min_prob,
        "max_days": max_days,
        "as_of": today.isoformat(),
        # Summary view: one row per expiration, the highest annualized return meeting the target.
        "by_expiration": [_candidate_json(c) for c in best_per_expiration(candidates)],
        "results": [_candidate_json(c) for c in candidates],
    }


def _candidate_json(c: Candidate) -> dict:
    return {
        "expiration": c.expiration.isoformat(),
        "days_to_expiry": c.days_to_expiry,
        "strike": c.strike,
        "bid": c.bid,
        "ask": c.ask,
        "implied_vol": c.implied_vol,
        "prob_otm": c.prob_otm,
        "premium_yield": c.premium_yield,
        "annualized_yield": c.annualized_yield,
    }


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
