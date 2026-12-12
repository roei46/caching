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
        client.put("/cache/cleanup_test/42", json={"value": "a", "ttl_seconds": 100})
        assert "42" in store.cache["cleanup_test"]

        monkeypatch.setattr(time, "time", lambda: 1200.0)
        for _ in range(50):
            if "42" not in store.cache["cleanup_test"]:
                break
            time.sleep(0.01)

        assert "42" not in store.cache["cleanup_test"]
