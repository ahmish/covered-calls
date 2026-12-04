from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.analysis import Contract
from app.data import PricePoint, ProviderError, TickerNotFound
from app.cache import TTLCache
from app.main import app, get_cache, get_provider

client = TestClient(app)


class FakeProvider:
    def __init__(self):
        self.spot_calls = 0
        self.history_calls = 0

    def get_spot(self, ticker):
        self.spot_calls += 1
        if ticker == "NOPE":
            raise TickerNotFound(ticker)
        if ticker == "BOOM":
            raise ProviderError("upstream down")
        return 100.0

    def get_calls(self, ticker, today, max_days):
        exp = today + timedelta(days=30)
        return [
            Contract(exp, 105.0, 3.0, 3.2, 0.3),
            Contract(exp, 115.0, 0.8, 0.9, 0.3),
            Contract(exp, 130.0, 0.1, 0.2, 0.3),
        ]

    def get_history(self, ticker, start):
        self.history_calls += 1
        self.history_start = start
        if ticker == "NOPE":
            raise TickerNotFound(ticker)
        if ticker == "BOOM":
            raise ProviderError("upstream down")
        return [PricePoint(start + timedelta(weeks=i), 90.0 + i) for i in range(3)]


provider = FakeProvider()
cache = TTLCache(ttl_seconds=300)


def setup_function():
    # Fresh provider and cache per test so cached data never leaks between tests.
    global provider, cache
    provider, cache = FakeProvider(), TTLCache(ttl_seconds=300)
    app.dependency_overrides[get_provider] = lambda: provider
    app.dependency_overrides[get_cache] = lambda: cache


def teardown_function():
    app.dependency_overrides.clear()


def test_health():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_index_served():
    r = client.get("/")
    assert r.status_code == 200
    assert "Covered Call Finder" in r.text


def test_chart_module_served_as_javascript():
    # Browsers refuse to run an ES module served with a non-JavaScript MIME type.
    r = client.get("/static/chart.js")
    assert r.status_code == 200
    assert r.headers["content-type"].split(";")[0] in ("text/javascript", "application/javascript")
    assert "export function createLineChart" in r.text
    assert client.get("/static/chart.css").status_code == 200


def test_recommendations_happy_path():
    r = client.get("/api/recommendations", params={"ticker": "aapl", "min_prob": 80})
    assert r.status_code == 200
    body = r.json()
    assert body["ticker"] == "AAPL"
    assert body["spot"] == 100.0
    assert body["results"]
    assert all(row["prob_otm"] >= 0.80 for row in body["results"])


def test_unknown_ticker_404():
    assert client.get("/api/recommendations", params={"ticker": "NOPE"}).status_code == 404


def test_provider_failure_502():
    assert client.get("/api/recommendations", params={"ticker": "BOOM"}).status_code == 502


def test_invalid_ticker_422():
    assert client.get("/api/recommendations", params={"ticker": "../etc"}).status_code == 422


def test_min_prob_out_of_range_422():
    r = client.get("/api/recommendations", params={"ticker": "AAPL", "min_prob": 10})
    assert r.status_code == 422


def test_by_expiration_summary_is_highest_annualized_per_date():
    body = client.get("/api/recommendations", params={"ticker": "AAPL", "min_prob": 80}).json()
    assert len(body["by_expiration"]) == len({r["expiration"] for r in body["results"]})
    for row in body["by_expiration"]:
        same_date = [r["annualized_yield"] for r in body["results"] if r["expiration"] == row["expiration"]]
        assert row["annualized_yield"] == max(same_date)


def test_defaults_match_form():
    # Keep in sync with the input values in app/static/index.html.
    body = client.get("/api/recommendations", params={"ticker": "AMZN"}).json()
    assert body["min_prob"] == 90.0
    assert body["max_days"] == 30


def test_market_today_uses_new_york_calendar():
    from datetime import date, datetime, timezone

    from app.main import market_today

    utc = timezone.utc
    # 7:30pm EST on Nov 22 is already Nov 23 in UTC: still Nov 22 for the market.
    assert market_today(datetime(2026, 11, 23, 0, 30, tzinfo=utc)) == date(2026, 11, 22)
    # Just after midnight Eastern (05:30 UTC in winter) is the new day.
    assert market_today(datetime(2026, 11, 23, 5, 30, tzinfo=utc)) == date(2026, 11, 23)
    # Daylight saving time: 11:30pm EDT on Jun 30 is 03:30 UTC Jul 1.
    assert market_today(datetime(2026, 7, 1, 3, 30, tzinfo=utc)) == date(2026, 6, 30)


def test_repeat_request_is_served_from_cache():
    first = client.get("/api/recommendations", params={"ticker": "AAPL"}).json()
    second = client.get("/api/recommendations", params={"ticker": "aapl"}).json()
    assert first["cached"] is False and second["cached"] is True
    assert second["data_as_of"] == first["data_as_of"]
    assert first["data_as_of"].endswith("Z")
    assert first["cache_ttl_seconds"] == 300
    assert provider.spot_calls == 1


def test_changing_min_prob_reuses_cached_data():
    client.get("/api/recommendations", params={"ticker": "AAPL", "min_prob": 90})
    r = client.get("/api/recommendations", params={"ticker": "AAPL", "min_prob": 60}).json()
    assert r["cached"] is True and r["min_prob"] == 60
    assert provider.spot_calls == 1


def test_different_window_is_a_separate_fetch():
    client.get("/api/recommendations", params={"ticker": "AAPL", "max_days": 30})
    r = client.get("/api/recommendations", params={"ticker": "AAPL", "max_days": 60}).json()
    assert r["cached"] is False
    assert provider.spot_calls == 2


def test_provider_errors_are_not_cached():
    assert client.get("/api/recommendations", params={"ticker": "BOOM"}).status_code == 502
    assert client.get("/api/recommendations", params={"ticker": "BOOM"}).status_code == 502
    assert provider.spot_calls == 2


def test_history_returns_weekly_closes_over_trailing_year():
    from app.main import market_today

    body = client.get("/api/history", params={"ticker": "amzn"}).json()
    assert body["ticker"] == "AMZN" and body["days"] == 365 and body["interval"] == "week"
    assert [p["close"] for p in body["points"]] == [90.0, 91.0, 92.0]
    assert body["points"][0]["date"] == (market_today() - timedelta(days=365)).isoformat()
    assert body["data_as_of"].endswith("Z") and body["cached"] is False


def test_history_is_cached_separately_from_the_chain():
    client.get("/api/recommendations", params={"ticker": "AAPL"})
    first = client.get("/api/history", params={"ticker": "AAPL"}).json()
    second = client.get("/api/history", params={"ticker": "AAPL"}).json()
    assert first["cached"] is False and second["cached"] is True
    assert provider.history_calls == 1 and provider.spot_calls == 1


def test_history_errors_map_like_recommendations():
    assert client.get("/api/history", params={"ticker": "NOPE"}).status_code == 404
    assert client.get("/api/history", params={"ticker": "BOOM"}).status_code == 502
    assert client.get("/api/history", params={"ticker": "../etc"}).status_code == 422
    assert client.get("/api/history", params={"ticker": "AAPL", "days": 3}).status_code == 422
    assert client.get("/api/history", params={"ticker": "AAPL", "days": 5000}).status_code == 422
