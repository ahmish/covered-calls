from datetime import date

import pytest

from app.data import ProviderError, TickerNotFound, YFinanceProvider


class FakeYfTicker:
    def __init__(self, options=(), underlying=None):
        self.options = options
        self._underlying = underlying or {}


def provider_returning(fake):
    p = YFinanceProvider()
    p._ticker = lambda ticker: fake
    return p


def test_no_options_with_quote_is_ticker_not_found():
    # A real ticker without listed options: Yahoo still returns the underlying quote.
    p = provider_returning(FakeYfTicker(options=(), underlying={"symbol": "BRK-A"}))
    with pytest.raises(TickerNotFound):
        p.get_calls("BRK-A", date(2026, 11, 22), 45)


def test_empty_response_without_quote_is_provider_error():
    # What yfinance yields when Yahoo rejects the request (crumb rate-limited).
    p = provider_returning(FakeYfTicker(options=(), underlying={}))
    with pytest.raises(ProviderError):
        p.get_calls("AAPL", date(2026, 11, 22), 45)
