"""Market data providers.

The app depends only on the OptionsProvider protocol, so swapping yfinance for
Polygon/Tradier (or a cached/stored version) later means adding one class.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol

import httpx

from app.analysis import Contract


class TickerNotFound(Exception):
    pass


class ProviderError(Exception):
    pass


@dataclass(frozen=True)
class PricePoint:
    """One weekly close, for the price chart."""

    day: date  # Monday of the week; `close` is the week's last close (so far, for this week)
    close: float


class OptionsProvider(Protocol):
    def get_spot(self, ticker: str) -> float: ...

    def get_calls(self, ticker: str, today: date, max_days: int) -> list[Contract]: ...

    def get_history(self, ticker: str, start: date) -> list[PricePoint]:
        """Weekly closes from `start` to the latest bar, oldest first (split-adjusted)."""
        ...


class YFinanceProvider:
    """Free, unofficial Yahoo Finance data. Fine for prototyping; can break or rate-limit."""

    def _ticker(self, ticker: str):
        import yfinance as yf  # imported lazily so tests don't need network/libs

        return yf.Ticker(ticker)

    def get_spot(self, ticker: str) -> float:
        try:
            price = self._ticker(ticker).fast_info["last_price"]
        except Exception as exc:  # yfinance raises many different things
            raise TickerNotFound(ticker) from exc
        if not price or price <= 0:
            raise TickerNotFound(ticker)
        return float(price)

    def get_calls(self, ticker: str, today: date, max_days: int) -> list[Contract]:
        t = self._ticker(ticker)
        try:
            expirations = list(t.options)
        except Exception as exc:
            raise ProviderError(str(exc)) from exc
        if not expirations:
            # yfinance returns no expirations both when the ticker truly has no options
            # and when Yahoo rejected the request (e.g. crumb fetch rate-limited with
            # HTTP 429, which yfinance logs and swallows). Only a real response carries
            # the underlying quote, so use that to tell the two apart.
            if not getattr(t, "_underlying", None):
                raise ProviderError(f"Empty options response for {ticker} (likely rate-limited)")
            raise TickerNotFound(f"{ticker} has no listed options")

        cutoff = today + timedelta(days=max_days)
        contracts: list[Contract] = []
        for exp_str in expirations:
            exp = datetime.strptime(exp_str, "%Y-%m-%d").date()
            if exp <= today or exp > cutoff:
                continue
            try:
                calls = t.option_chain(exp_str).calls
            except Exception as exc:
                raise ProviderError(str(exc)) from exc
            for row in calls.itertuples():
                contracts.append(
                    Contract(
                        expiration=exp,
                        strike=float(row.strike),
                        bid=float(row.bid or 0.0),
                        ask=float(row.ask or 0.0),
                        implied_vol=float(row.impliedVolatility or 0.0),
                    )
                )
        return contracts

    def get_history(self, ticker: str, start: date) -> list[PricePoint]:
        try:
            df = self._ticker(ticker).history(start=start.isoformat(), interval="1wk", auto_adjust=True)
        except Exception as exc:
            raise ProviderError(str(exc)) from exc
        points = [
            PricePoint(ts.date(), float(close))
            for ts, close in df["Close"].items()
            if close == close and close > 0  # drop NaN rows
        ] if not df.empty else []
        if not points:
            raise TickerNotFound(f"No price history for {ticker}")
        return points


# Credentials come only from the environment, never from source. The names match
# Alpaca's auth headers. Shells and some hosts reject "-" in variable names, so the
# conventional underscore spelling (APCA_API_KEY_ID) is accepted as a fallback.
ALPACA_KEY_ENV = ("APCA-API-KEY-ID", "APCA_API_KEY_ID")
ALPACA_SECRET_ENV = ("APCA-API-SECRET-KEY", "APCA_API_SECRET_KEY")
ALPACA_DATA_URL = "https://data.alpaca.markets"
ALPACA_MAX_PAGES = 20  # 1000 contracts/page; guards against a runaway pagination loop


DOTENV_PATH = Path(__file__).resolve().parent.parent / ".env"  # git-ignored


def read_dotenv(path: Path) -> dict[str, str]:
    """Minimal KEY=VALUE parser for a local .env file (comments, `export`, quotes)."""
    values: dict[str, str] = {}
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _first_value(names: tuple[str, ...], *sources: dict[str, str]) -> str | None:
    for source in sources:
        for name in names:
            if source.get(name):
                return source[name]
    return None


def alpaca_credentials(dotenv_path: Path = DOTENV_PATH) -> tuple[str, str] | None:
    """Environment variables win; a local .env file is the fallback (for development)."""
    sources = (dict(os.environ), read_dotenv(dotenv_path))
    key = _first_value(ALPACA_KEY_ENV, *sources)
    secret = _first_value(ALPACA_SECRET_ENV, *sources)
    return (key, secret) if key and secret else None


def parse_occ_symbol(symbol: str) -> tuple[date, str, float]:
    """Split an OCC option symbol like AAPL241220C00150000 into (expiry, 'C'|'P', strike).

    The root varies in length, so parse the fixed-width 15-char suffix:
    YYMMDD + C/P + strike * 1000 as 8 digits.
    """
    suffix = symbol[-15:]
    expiry = datetime.strptime(suffix[:6], "%y%m%d").date()
    return expiry, suffix[6], int(suffix[7:]) / 1000.0


class AlpacaProvider:
    """Alpaca Market Data API. On the free plan, stock prices come from the IEX feed
    and option quotes from the 'indicative' feed (delayed, derived from OPRA)."""

    def __init__(self, key_id: str, secret_key: str, client: httpx.Client | None = None):
        self._client = client or httpx.Client(base_url=ALPACA_DATA_URL, timeout=15.0)
        self._headers = {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret_key}

    def _get(self, path: str, params: dict) -> dict:
        try:
            r = self._client.get(path, params=params, headers=self._headers)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Alpaca request failed: {exc!r}") from exc
        if r.status_code in (401, 403):
            # Bad/missing keys or a plan that doesn't cover the data: a server-side
            # problem, not the user's ticker.
            raise ProviderError(f"Alpaca auth/subscription error {r.status_code}: {r.text[:200]}")
        if r.status_code in (404, 422):
            raise TickerNotFound(r.text[:200])
        if r.status_code >= 400:
            raise ProviderError(f"Alpaca error {r.status_code}: {r.text[:200]}")
        try:
            return r.json()
        except ValueError as exc:
            raise ProviderError("Alpaca returned non-JSON response") from exc

    def get_spot(self, ticker: str) -> float:
        body = self._get("/v2/stocks/trades/latest", {"symbols": ticker, "feed": "iex"})
        trade = (body.get("trades") or {}).get(ticker)
        price = trade.get("p") if trade else None
        if not price or price <= 0:
            raise TickerNotFound(ticker)
        return float(price)

    def get_calls(self, ticker: str, today: date, max_days: int) -> list[Contract]:
        params = {
            "feed": "indicative",
            "type": "call",
            "expiration_date_gte": (today + timedelta(days=1)).isoformat(),
            "expiration_date_lte": (today + timedelta(days=max_days)).isoformat(),
            "limit": 1000,
        }
        contracts: list[Contract] = []
        for _ in range(ALPACA_MAX_PAGES):
            body = self._get(f"/v1beta1/options/snapshots/{ticker}", params)
            for symbol, snap in (body.get("snapshots") or {}).items():
                try:
                    expiry, right, strike = parse_occ_symbol(symbol)
                except ValueError:
                    continue
                if right != "C":
                    continue
                quote = snap.get("latestQuote") or {}
                contracts.append(
                    Contract(
                        expiration=expiry,
                        strike=strike,
                        bid=float(quote.get("bp") or 0.0),
                        ask=float(quote.get("ap") or 0.0),
                        # Missing IV -> 0, which find_candidates skips as unusable.
                        implied_vol=float(snap.get("impliedVolatility") or 0.0),
                    )
                )
            token = body.get("next_page_token")
            if not token:
                break
            params = {**params, "page_token": token}
        else:
            raise ProviderError(f"Alpaca pagination exceeded {ALPACA_MAX_PAGES} pages for {ticker}")

        if not contracts:
            raise TickerNotFound(f"{ticker} has no listed calls in the next {max_days} days")
        return contracts

    def get_history(self, ticker: str, start: date) -> list[PricePoint]:
        # Weekly bars are stamped with the week's Monday at midnight New York time
        # (e.g. 2026-11-23T05:00:00Z), so the first 10 characters are that Monday; the
        # close is the week's last trading day, or the latest trade for the current week.
        # IEX closes can differ by a few cents from the consolidated close; fine for a
        # context chart.
        params = {"timeframe": "1Week", "start": start.isoformat(), "feed": "iex",
                  "adjustment": "split", "limit": 10000}
        points: list[PricePoint] = []
        for _ in range(ALPACA_MAX_PAGES):
            body = self._get(f"/v2/stocks/{ticker}/bars", params)
            for bar in body.get("bars") or []:
                try:
                    day = date.fromisoformat(bar["t"][:10])
                    close = float(bar["c"])
                except (KeyError, TypeError, ValueError):
                    continue
                if close > 0:
                    points.append(PricePoint(day, close))
            token = body.get("next_page_token")
            if not token:
                break
            params = {**params, "page_token": token}
        else:
            raise ProviderError(f"Alpaca bar pagination exceeded {ALPACA_MAX_PAGES} pages for {ticker}")

        if not points:
            raise TickerNotFound(f"No price history for {ticker}")
        return sorted(points, key=lambda p: p.day)
