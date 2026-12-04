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


class FakeHistory:
    def __init__(self, rows):
        self.empty = not rows
        self._rows = rows

    def __getitem__(self, column):
        assert column == "Close"
        return self

    def items(self):
        return iter(self._rows)


def test_history_drops_nan_rows():
    from datetime import datetime

    fake = FakeYfTicker()
    seen = {}

    def history(**kw):
        seen.update(kw)
        return FakeHistory([
            (datetime(2026, 6, 1), 261.2), (datetime(2026, 6, 8), float("nan")), (datetime(2026, 6, 15), 249.99),
        ])

    fake.history = history
    points = provider_returning(fake).get_history("AMZN", date(2026, 6, 1))
    assert [(p.day, p.close) for p in points] == [(date(2026, 6, 1), 261.2), (date(2026, 6, 15), 249.99)]
    assert seen["interval"] == "1wk"


def test_empty_history_is_ticker_not_found():
    fake = FakeYfTicker()
    fake.history = lambda **kw: FakeHistory([])
    with pytest.raises(TickerNotFound):
        provider_returning(fake).get_history("ZZZZ", date(2026, 6, 1))
