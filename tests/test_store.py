from caching.schemas import PutRequest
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
