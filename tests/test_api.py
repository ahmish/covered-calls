from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.analysis import Contract
from app.data import ProviderError, TickerNotFound
from app.main import app, get_provider

client = TestClient(app)


class FakeProvider:
    def get_spot(self, ticker):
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


def setup_function():
    app.dependency_overrides[get_provider] = lambda: FakeProvider()


def teardown_function():
    app.dependency_overrides.clear()


def test_health():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_index_served():
    r = client.get("/")
    assert r.status_code == 200
    assert "Covered Call Finder" in r.text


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
