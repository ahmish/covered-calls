from datetime import date

import httpx
import pytest

from app import data
from app.data import (
    AlpacaProvider,
    ProviderError,
    TickerNotFound,
    alpaca_credentials,
    parse_occ_symbol,
)

TODAY = date(2026, 11, 22)


def make_provider(handler):
    client = httpx.Client(base_url="https://data.alpaca.markets", transport=httpx.MockTransport(handler))
    return AlpacaProvider("key-id", "secret", client=client)


def snapshot(bid, ask, iv):
    snap = {"latestQuote": {"bp": bid, "ap": ask}}
    if iv is not None:
        snap["impliedVolatility"] = iv
    return snap


def test_parse_occ_symbol():
    assert parse_occ_symbol("AAPL261218C00150000") == (date(2026, 12, 18), "C", 150.0)
    assert parse_occ_symbol("F261218P00012500") == (date(2026, 12, 18), "P", 12.5)


def test_sends_auth_headers_and_reads_spot():
    seen = {}

    def handler(request):
        seen.update(request.headers)
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"trades": {"AAPL": {"p": 342.56}}})

    assert make_provider(handler).get_spot("AAPL") == 342.56
    assert seen["apca-api-key-id"] == "key-id"
    assert seen["apca-api-secret-key"] == "secret"
    assert seen["params"] == {"symbols": "AAPL", "feed": "iex"}


def test_unknown_symbol_spot_is_not_found():
    p = make_provider(lambda r: httpx.Response(200, json={"trades": {}}))
    with pytest.raises(TickerNotFound):
        p.get_spot("ZZZZQX")


def test_get_calls_parses_and_paginates():
    calls = []

    def handler(request):
        params = dict(request.url.params)
        calls.append(params)
        assert request.url.path == "/v1beta1/options/snapshots/AAPL"
        if "page_token" not in params:
            return httpx.Response(200, json={
                "snapshots": {
                    "AAPL261204C00350000": snapshot(1.0, 1.25, 0.38),
                    "AAPL261204P00330000": snapshot(2.0, 2.2, 0.40),  # put: ignored
                },
                "next_page_token": "abc",
            })
        return httpx.Response(200, json={
            "snapshots": {"AAPL261211C00360000": snapshot(0.5, 0.7, None)},  # no IV
            "next_page_token": None,
        })

    contracts = make_provider(handler).get_calls("AAPL", TODAY, 30)

    assert [(c.expiration, c.strike, c.bid, c.ask, c.implied_vol) for c in contracts] == [
        (date(2026, 12, 4), 350.0, 1.0, 1.25, 0.38),
        (date(2026, 12, 11), 360.0, 0.5, 0.7, 0.0),
    ]
    assert calls[0]["type"] == "call"
    assert calls[0]["feed"] == "indicative"
    assert calls[0]["expiration_date_gte"] == "2026-11-23"
    assert calls[0]["expiration_date_lte"] == "2026-12-22"
    assert calls[1]["page_token"] == "abc"


def test_no_contracts_is_not_found():
    p = make_provider(lambda r: httpx.Response(200, json={"snapshots": {}, "next_page_token": None}))
    with pytest.raises(TickerNotFound):
        p.get_calls("BRK.A", TODAY, 45)


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_auth_rate_limit_and_server_errors_are_provider_errors(status):
    p = make_provider(lambda r: httpx.Response(status, json={"message": "nope"}))
    with pytest.raises(ProviderError):
        p.get_spot("AAPL")


def test_network_failure_is_provider_error():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(ProviderError):
        make_provider(handler).get_spot("AAPL")


def test_runaway_pagination_is_capped(monkeypatch):
    monkeypatch.setattr(data, "ALPACA_MAX_PAGES", 3)
    p = make_provider(lambda r: httpx.Response(200, json={"snapshots": {}, "next_page_token": "again"}))
    with pytest.raises(ProviderError):
        p.get_calls("AAPL", TODAY, 45)


@pytest.fixture
def clean_env(monkeypatch):
    for name in data.ALPACA_KEY_ENV + data.ALPACA_SECRET_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_no_credentials_anywhere(clean_env, tmp_path):
    assert alpaca_credentials(tmp_path / "missing.env") is None


def test_credentials_from_env_hyphenated(clean_env, tmp_path):
    clean_env.setenv("APCA-API-KEY-ID", "k")
    clean_env.setenv("APCA-API-SECRET-KEY", "s")
    assert alpaca_credentials(tmp_path / "missing.env") == ("k", "s")


def test_credentials_from_env_underscore(clean_env, tmp_path):
    clean_env.setenv("APCA_API_KEY_ID", "k")
    clean_env.setenv("APCA_API_SECRET_KEY", "s")
    assert alpaca_credentials(tmp_path / "missing.env") == ("k", "s")


def test_credentials_from_dotenv(clean_env, tmp_path):
    f = tmp_path / ".env"
    f.write_text('# comment\nexport APCA_API_KEY_ID="file-k"\nAPCA_API_SECRET_KEY=\'file-s\'\n')
    assert alpaca_credentials(f) == ("file-k", "file-s")


def test_env_takes_precedence_over_dotenv(clean_env, tmp_path):
    f = tmp_path / ".env"
    f.write_text("APCA_API_KEY_ID=file-k\nAPCA_API_SECRET_KEY=file-s\n")
    clean_env.setenv("APCA-API-KEY-ID", "env-k")
    clean_env.setenv("APCA-API-SECRET-KEY", "env-s")
    assert alpaca_credentials(f) == ("env-k", "env-s")


def bar(day, close):
    return {"t": f"{day}T05:00:00Z", "o": close, "h": close, "l": close, "c": close, "v": 1}


def test_get_history_parses_weekly_bars_and_paginates():
    calls = []

    def handler(request):
        params = dict(request.url.params)
        calls.append(params)
        assert request.url.path == "/v2/stocks/AMZN/bars"
        if "page_token" not in params:
            return httpx.Response(200, json={
                "bars": [bar("2026-06-08", 256.53), bar("2026-06-01", 261.2), {"t": "bad"}],
                "next_page_token": "abc",
            })
        return httpx.Response(200, json={"bars": [bar("2026-06-15", 249.99)], "next_page_token": None})

    points = make_provider(handler).get_history("AMZN", date(2026, 6, 1))

    assert [(p.day, p.close) for p in points] == [
        (date(2026, 6, 1), 261.2), (date(2026, 6, 8), 256.53), (date(2026, 6, 15), 249.99),
    ]
    assert calls[0]["timeframe"] == "1Week" and calls[0]["feed"] == "iex"
    assert calls[0]["adjustment"] == "split" and calls[0]["start"] == "2026-06-01"
    assert calls[1]["page_token"] == "abc"


def test_get_history_without_bars_is_not_found():
    p = make_provider(lambda r: httpx.Response(200, json={"bars": None, "next_page_token": None}))
    with pytest.raises(TickerNotFound):
        p.get_history("ZZZZ", TODAY)
