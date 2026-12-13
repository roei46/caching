import time

import pytest

from caching.schemas import EvictionPolicy, PutRequest
from caching.store import CacheStore


def test_get_returns_value_after_put() -> None:
    store = CacheStore()

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value={"name": "Roei"})
    )

    assert store.get_cache(namespace="users", key="42") == {
        "value": {"name": "Roei"},
        "ttl_remaining": None,
    }


def test_delete_none() -> None:
    store = CacheStore()

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value={"name": "Roei"})
    )
    store.delete_cache(namespace="users", key="42")

    assert store.get_cache(namespace="users", key="42") is None


def test_namespace_isolation() -> None:
    store = CacheStore()

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value={"name": "Roei"})
    )

    store.put_cache(
        namespace="products", key="42", item=PutRequest(value={"name": "Roony"})
    )

    print("store is: ", store.cache)

    assert store.get_cache(namespace="users", key="42") == {
        "value": {"name": "Roei"},
        "ttl_remaining": None,
    }

    assert store.get_cache(namespace="products", key="42") == {
        "value": {"name": "Roony"},
        "ttl_remaining": None,
    }

    store.delete_cache(namespace="users", key="42")

    assert store.get_cache(namespace="products", key="42") == {
        "value": {"name": "Roony"},
        "ttl_remaining": None,
    }


def test_get_returns_None() -> None:
    store = CacheStore()

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value={"name": "Roei"})
    )

    assert store.get_cache(namespace="users", key="41") is None


def test_key_with_ttl_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore()
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    store.put_cache(
        namespace="users",
        key="42",
        item=PutRequest(value={"name": "Roei"}, ttl_seconds=300),
    )

    monkeypatch.setattr(time, "time", lambda: 1200.0)
    assert store.get_cache(namespace="users", key="42") == {
        "value": {"name": "Roei"},
        "ttl_remaining": 100.0,
    }

    monkeypatch.setattr(time, "time", lambda: 1400.0)
    assert store.get_cache(namespace="users", key="42") is None


def test_key_without_ttl_never_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore()
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value={"name": "Roei"})
    )

    monkeypatch.setattr(time, "time", lambda: 1_000_000.0)
    assert store.get_cache(namespace="users", key="42") == {
        "value": {"name": "Roei"},
        "ttl_remaining": None,
    }


def test_ttl_left(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore()
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value="a", ttl_seconds=300)
    )
    store.put_cache(namespace="users", key="no_ttl", item=PutRequest(value="b"))

    monkeypatch.setattr(time, "time", lambda: 1200.0)
    assert store.ttl_left(namespace="users", key="42") == 100.0
    assert store.ttl_left(namespace="users", key="no_ttl") == -1
    assert store.ttl_left(namespace="users", key="never_saved") is None


def test_update_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore()
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value="a", ttl_seconds=300)
    )

    monkeypatch.setattr(time, "time", lambda: 1200.0)
    assert store.update_ttl(namespace="users", key="42", ttl=60) is True
    assert store.ttl_left(namespace="users", key="42") == 60.0
    assert store.update_ttl(namespace="users", key="never_saved", ttl=60) is False


def test_is_exist_false_after_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore()
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value="a", ttl_seconds=300)
    )

    monkeypatch.setattr(time, "time", lambda: 1200.0)
    assert store.is_exist(namespace="users", key="42") is True

    monkeypatch.setattr(time, "time", lambda: 1400.0)
    assert store.is_exist(namespace="users", key="42") is False


def test_clean_cache_removes_only_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore()
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    store.put_cache(
        namespace="users", key="42", item=PutRequest(value="a", ttl_seconds=300)
    )
    store.put_cache(
        namespace="users", key="7", item=PutRequest(value="b", ttl_seconds=100)
    )
    store.put_cache(namespace="users", key="no_ttl", item=PutRequest(value="c"))

    monkeypatch.setattr(time, "time", lambda: 1200.0)
    store.clean_cache()

    assert list(store.cache["users"]) == ["42", "no_ttl"]


def test_eviction_removes_oldest_when_full() -> None:
    store = CacheStore(max_memory_bytes=150)

    store.put_cache(namespace="users", key="a", item=PutRequest(value="x"))
    store.put_cache(namespace="users", key="b", item=PutRequest(value="x"))
    store.put_cache(namespace="users", key="c", item=PutRequest(value="x"))

    assert list(store.cache["users"]) == ["b", "c"]
    assert store.memory_used["users"] == 108


def test_update_does_not_evict_other_keys() -> None:
    store = CacheStore(max_memory_bytes=110)

    store.put_cache(namespace="users", key="a", item=PutRequest(value="x"))
    store.put_cache(namespace="users", key="b", item=PutRequest(value="x"))
    store.put_cache(namespace="users", key="a", item=PutRequest(value="y"))

    assert sorted(store.cache["users"]) == ["a", "b"]
    assert store.memory_used["users"] == 108


def test_memory_goes_down_on_delete_and_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = CacheStore()
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    store.put_cache(namespace="users", key="a", item=PutRequest(value="x"))
    store.put_cache(
        namespace="users", key="b", item=PutRequest(value="x", ttl_seconds=100)
    )
    assert store.memory_used["users"] == 108

    store.delete_cache(namespace="users", key="a")
    assert store.memory_used["users"] == 54

    monkeypatch.setattr(time, "time", lambda: 1200.0)
    store.clean_cache()
    assert store.memory_used["users"] == 0


def test_entry_bigger_than_limit_is_rejected() -> None:
    store = CacheStore(max_memory_bytes=100)
    store.put_cache(namespace="users", key="a", item=PutRequest(value="x"))

    result = store.put_cache(
        namespace="users", key="big", item=PutRequest(value="x" * 200)
    )

    assert result is None
    assert list(store.cache["users"]) == ["a"]
    assert store.memory_used["users"] == 54


def fill_three_keys(store: CacheStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """a: TTL 500, 2 reads (last at 1003); b: no TTL, 1 read (last at 1004);
    c: TTL 50, 3 reads (last at 1005). Then d is saved and one key is evicted.
    LRU -> a, LFU -> b, TTL -> c: each policy has a different victim."""
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    store.put_cache(
        namespace="users", key="a", item=PutRequest(value="x", ttl_seconds=500)
    )
    monkeypatch.setattr(time, "time", lambda: 1001.0)
    store.put_cache(namespace="users", key="b", item=PutRequest(value="x"))
    monkeypatch.setattr(time, "time", lambda: 1002.0)
    store.put_cache(
        namespace="users", key="c", item=PutRequest(value="x", ttl_seconds=50)
    )

    monkeypatch.setattr(time, "time", lambda: 1003.0)
    store.get_cache(namespace="users", key="a")
    store.get_cache(namespace="users", key="a")
    monkeypatch.setattr(time, "time", lambda: 1004.0)
    store.get_cache(namespace="users", key="b")
    monkeypatch.setattr(time, "time", lambda: 1005.0)
    for _ in range(3):
        store.get_cache(namespace="users", key="c")

    monkeypatch.setattr(time, "time", lambda: 1006.0)
    store.put_cache(namespace="users", key="d", item=PutRequest(value="x"))


def test_lru_evicts_least_recently_read(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore(max_memory_bytes=170, policy=EvictionPolicy.LRU)
    fill_three_keys(store, monkeypatch)

    assert sorted(store.cache["users"]) == ["b", "c", "d"]


def test_lfu_evicts_least_frequently_read(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore(max_memory_bytes=170, policy=EvictionPolicy.LFU)
    fill_three_keys(store, monkeypatch)

    assert sorted(store.cache["users"]) == ["a", "c", "d"]


def test_ttl_policy_evicts_soonest_to_expire(monkeypatch: pytest.MonkeyPatch) -> None:
    store = CacheStore(max_memory_bytes=170, policy=EvictionPolicy.TTL)
    fill_three_keys(store, monkeypatch)

    assert sorted(store.cache["users"]) == ["a", "b", "d"]


def test_ttl_policy_skips_deleted_and_updated_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    store = CacheStore(max_memory_bytes=170, policy=EvictionPolicy.TTL)
    store.put_cache(
        namespace="users", key="a", item=PutRequest(value="x", ttl_seconds=10)
    )
    store.put_cache(
        namespace="users", key="b", item=PutRequest(value="x", ttl_seconds=20)
    )
    store.put_cache(
        namespace="users", key="c", item=PutRequest(value="x", ttl_seconds=30)
    )

    store.update_ttl(namespace="users", key="a", ttl=100)
    store.delete_cache(namespace="users", key="b")

    store.put_cache(namespace="users", key="d", item=PutRequest(value="x"))
    store.put_cache(namespace="users", key="e", item=PutRequest(value="x"))

    assert sorted(store.cache["users"]) == ["a", "d", "e"]


def test_lfu_works_after_delete() -> None:
    store = CacheStore(max_memory_bytes=170, policy=EvictionPolicy.LFU)
    for key in ["a", "b", "c"]:
        store.put_cache(namespace="users", key=key, item=PutRequest(value="x"))

    store.get_cache(namespace="users", key="b")
    for _ in range(2):
        store.get_cache(namespace="users", key="c")

    store.delete_cache(namespace="users", key="a")

    store.put_cache(namespace="users", key="d", item=PutRequest(value="x"))
    for _ in range(3):
        store.get_cache(namespace="users", key="d")

    store.put_cache(namespace="users", key="e", item=PutRequest(value="x"))

    assert sorted(store.cache["users"]) == ["c", "d", "e"]
