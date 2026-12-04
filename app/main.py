from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.analysis import Candidate, Contract, best_per_expiration, find_candidates
from app.cache import TTLCache, cache_ttl_seconds
from app.data import (
    AlpacaProvider,
    OptionsProvider,
    PricePoint,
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


@dataclass(frozen=True)
class MarketSnapshot:
    """Spot and chain fetched together, so probabilities use a consistent pair."""

    spot: float
    contracts: list[Contract]


@lru_cache(maxsize=1)
def get_cache() -> TTLCache:
    # Per-process cache shared by the chain and chart endpoints (keys are namespaced); TTL from CACHE_TTL_SECONDS (env or .env), default 5 minutes.
    ttl = cache_ttl_seconds()
    log.info("Market data cache TTL: %ss", ttl)
    return TTLCache(ttl_seconds=ttl)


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
    cache: TTLCache = Depends(get_cache),
) -> dict:
    ticker = _clean_ticker(ticker)
    today = market_today()

    def fetch() -> MarketSnapshot:
        return MarketSnapshot(provider.get_spot(ticker), provider.get_calls(ticker, today, max_days))

    try:
        # Keyed on the market date too, so DTE never comes from a previous day's fetch.
        # min_prob is not in the key: changing it re-filters cached data without a fetch.
        snap = cache.get_or_fetch(("chain", ticker, max_days, today), fetch)
    except TickerNotFound:
        raise HTTPException(status_code=404, detail=f"No options data found for {ticker}")
    except ProviderError as exc:
        raise _provider_failure(ticker, exc)

    spot = snap.value.spot
    candidates = find_candidates(spot, snap.value.contracts, min_prob / 100.0, today)
    return {
        "ticker": ticker,
        "spot": spot,
        "min_prob": min_prob,
        "max_days": max_days,
        "as_of": today.isoformat(),
        # When the market data was received from the provider (UTC), and whether this
        # response was served from the cache.
        "data_as_of": snap.fetched_at.isoformat().replace("+00:00", "Z"),
        "cached": snap.hit,
        "cache_ttl_seconds": cache.ttl_seconds,
        # Summary view: one row per expiration, the highest annualized return meeting the target.
        "by_expiration": [_candidate_json(c) for c in best_per_expiration(candidates)],
        "results": [_candidate_json(c) for c in candidates],
    }


@app.get("/api/history")
def history(
    ticker: str,
    days: int = Query(365, ge=28, le=1825, description="Trailing calendar days of weekly closes"),
    provider: OptionsProvider = Depends(get_provider),
    cache: TTLCache = Depends(get_cache),
) -> dict:
    """Weekly closes over the trailing year, for the price chart above the results."""
    ticker = _clean_ticker(ticker)
    today = market_today()
    start = today - timedelta(days=days)
    try:
        snap = cache.get_or_fetch(("history", ticker, days, today),
                                  lambda: provider.get_history(ticker, start))
    except TickerNotFound:
        raise HTTPException(status_code=404, detail=f"No price history found for {ticker}")
    except ProviderError as exc:
        raise _provider_failure(ticker, exc)

    points: list[PricePoint] = snap.value
    return {
        "ticker": ticker,
        "days": days,
        "interval": "week",
        "data_as_of": snap.fetched_at.isoformat().replace("+00:00", "Z"),
        "cached": snap.hit,
        "points": [{"date": p.day.isoformat(), "close": p.close} for p in points],
    }


def _clean_ticker(ticker: str) -> str:
    ticker = ticker.strip().upper()
    if not TICKER_RE.match(ticker):
        raise HTTPException(status_code=422, detail="Invalid ticker symbol")
    return ticker


def _provider_failure(ticker: str, exc: ProviderError) -> HTTPException:
    log.warning("Provider error for %s: %s", ticker, exc)
    return HTTPException(status_code=502, detail="Market data provider error, try again shortly")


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
