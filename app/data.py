"""Market data providers.

The app depends only on the OptionsProvider protocol, so swapping yfinance for
Polygon/Tradier (or a cached/stored version) later means adding one class.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Protocol

from app.analysis import Contract


class TickerNotFound(Exception):
    pass


class ProviderError(Exception):
    pass


class OptionsProvider(Protocol):
    def get_spot(self, ticker: str) -> float: ...

    def get_calls(self, ticker: str, today: date, max_days: int) -> list[Contract]: ...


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
