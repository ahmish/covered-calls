import pytest

from app.cache import DEFAULT_TTL_SECONDS, TTLCache, cache_ttl_seconds


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def counter():
    calls = {"n": 0}

    def fetch():
        calls["n"] += 1
        return f"value-{calls['n']}"

    return fetch, calls


def test_hit_within_ttl_and_refetch_after_expiry():
    clock = FakeClock()
    cache = TTLCache(ttl_seconds=300, clock=clock)
    fetch, calls = counter()

    first = cache.get_or_fetch("AAPL", fetch)
    clock.now += 299
    second = cache.get_or_fetch("AAPL", fetch)
    assert (first.hit, second.hit) == (False, True)
    assert second.value == first.value and second.fetched_at == first.fetched_at

    clock.now += 1  # exactly at expiry: stale
    third = cache.get_or_fetch("AAPL", fetch)
    assert third.hit is False and third.value == "value-2"
    assert calls["n"] == 2


def test_keys_are_independent():
    cache = TTLCache(ttl_seconds=300, clock=FakeClock())
    fetch, calls = counter()
    cache.get_or_fetch(("AAPL", 30), fetch)
    cache.get_or_fetch(("AAPL", 60), fetch)
    assert calls["n"] == 2 and len(cache) == 2


def test_failed_fetch_is_not_cached():
    cache = TTLCache(ttl_seconds=300, clock=FakeClock())

    def boom():
        raise RuntimeError("upstream down")

    with pytest.raises(RuntimeError):
        cache.get_or_fetch("AAPL", boom)
    assert len(cache) == 0


def test_zero_ttl_disables_caching():
    cache = TTLCache(ttl_seconds=0, clock=FakeClock())
    fetch, calls = counter()
    assert not cache.get_or_fetch("AAPL", fetch).hit
    assert not cache.get_or_fetch("AAPL", fetch).hit
    assert calls["n"] == 2 and len(cache) == 0


def test_least_recently_used_entry_is_evicted():
    cache = TTLCache(ttl_seconds=300, max_entries=2, clock=FakeClock())
    fetch, calls = counter()
    cache.get_or_fetch("A", fetch)
    cache.get_or_fetch("B", fetch)
    cache.get_or_fetch("A", fetch)  # touch A so B is the oldest
    cache.get_or_fetch("C", fetch)  # evicts B
    assert cache.get_or_fetch("A", fetch).hit
    assert not cache.get_or_fetch("B", fetch).hit


def test_negative_ttl_rejected():
    with pytest.raises(ValueError):
        TTLCache(ttl_seconds=-1)


@pytest.fixture
def no_env_ttl(monkeypatch):
    monkeypatch.delenv("CACHE_TTL_SECONDS", raising=False)
    return monkeypatch


def test_ttl_defaults_to_five_minutes(no_env_ttl, tmp_path):
    assert DEFAULT_TTL_SECONDS == 300
    assert cache_ttl_seconds(tmp_path / "missing.env") == 300


def test_ttl_from_env_beats_dotenv(no_env_ttl, tmp_path):
    f = tmp_path / ".env"
    f.write_text("CACHE_TTL_SECONDS=60\n")
    assert cache_ttl_seconds(f) == 60
    no_env_ttl.setenv("CACHE_TTL_SECONDS", "900")
    assert cache_ttl_seconds(f) == 900


@pytest.mark.parametrize("bad", ["abc", "-5"])
def test_invalid_ttl_rejected(no_env_ttl, tmp_path, bad):
    no_env_ttl.setenv("CACHE_TTL_SECONDS", bad)
    with pytest.raises(ValueError):
        cache_ttl_seconds(tmp_path / "missing.env")
