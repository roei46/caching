import asyncio
import time
from collections.abc import Coroutine
from typing import Any

import pytest
from fastapi.testclient import TestClient

from caching.main import app, store


def test_background_cleanup_removes_expired_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_sleep = asyncio.sleep

    def fast_sleep(seconds: float) -> Coroutine[Any, Any, None]:
        return real_sleep(0.01)

    monkeypatch.setattr(asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    with TestClient(app) as client:
        client.post("/namespaces/cleanup_test", json={})
        client.put("/cache/cleanup_test/42", json={"value": "a", "ttl_seconds": 100})
        assert "42" in store.cache["cleanup_test"]

        monkeypatch.setattr(time, "time", lambda: 1200.0)
        for _ in range(50):
            if "42" not in store.cache["cleanup_test"]:
                break
            time.sleep(0.01)

        assert "42" not in store.cache["cleanup_test"]


def test_namespace_calls_over_http() -> None:
    with TestClient(app) as client:
        assert client.post("/namespaces/api_users", json={}).status_code == 201
        assert client.post("/namespaces/api_users", json={}).status_code == 409

        # PUT to a namespace that was never created
        response = client.put("/cache/api_missing/a", json={"value": "x"})
        assert response.status_code == 404

        client.put("/cache/api_users/a", json={"value": "x"})
        assert client.get("/namespaces/api_users/stats").json()["keys"] == 1
        assert "api_users" in client.get("/namespaces").json()["namespaces"]

        # flush: keys are gone, the namespace stays
        assert client.post("/namespaces/api_users/flush").status_code == 204
        stats = client.get("/namespaces/api_users/stats")
        assert stats.status_code == 200
        assert stats.json()["keys"] == 0

        # delete: the namespace is gone
        assert client.delete("/namespaces/api_users").status_code == 204
        assert client.get("/namespaces/api_users/stats").status_code == 404
        assert client.delete("/namespaces/api_users").status_code == 404
        assert "api_users" not in client.get("/namespaces").json()["namespaces"]


def test_bulk_keys_and_get_or_set_over_http() -> None:
    with TestClient(app) as client:
        client.post("/namespaces/api_bulk", json={"max_memory_bytes": 1000})

        # MSET: 201, or 413 when the batch can't fit
        response = client.post(
            "/cache/api_bulk/_mset",
            json={"items": {"user:1": {"value": "a"}, "user:2": {"value": "b"}}},
        )
        assert response.status_code == 201
        assert response.json() == {"stored": True}
        too_big = {"items": {"c": {"value": "z" * 2000}}}
        assert client.post("/cache/api_bulk/_mset", json=too_big).status_code == 413

        # MGET
        response = client.post(
            "/cache/api_bulk/_mget", json={"keys": ["user:1", "missing"]}
        )
        assert response.json()["results"] == {
            "user:1": {"value": "a", "found": True},
            "missing": {"value": None, "found": False},
        }

        # KEYS with pattern and paging in the query string
        response = client.get(
            "/namespaces/api_bulk/keys",
            params={"pattern": "user:*", "limit": 1, "offset": 1},
        )
        assert response.json() == {"keys": ["user:2"], "total": 2}

        # get-or-set: stores once, then returns the stored value
        url = "/cache/api_bulk/new/get-or-set"
        first = client.post(url, json={"value": "v1"}).json()
        assert first == {"value": "v1", "from_cache": False}
        second = client.post(url, json={"value": "v2"}).json()
        assert second == {"value": "v1", "from_cache": True}

        # MDELETE
        response = client.post(
            "/cache/api_bulk/_mdelete", json={"keys": ["user:1", "missing"]}
        )
        assert response.json() == {"deleted": 1}

        # a namespace that was never created → 404 everywhere
        assert (
            client.post("/cache/api_nope/_mget", json={"keys": []}).status_code == 404
        )
        assert client.get("/namespaces/api_nope/keys").status_code == 404
        assert (
            client.post("/cache/api_nope/a/get-or-set", json={"value": "x"}).status_code
            == 404
        )

        client.delete("/namespaces/api_bulk")
