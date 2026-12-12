import json
import time
from typing import Any

from caching.schemas import CacheEntry, PutRequest

ENTRY_OVERHEAD_BYTES = 50


class CacheStore:
    def __init__(self, max_memory_bytes: int = 1_000_000) -> None:
        self.cache: dict[str, dict[str, CacheEntry]] = {}
        self.memory_used: dict[str, int] = {}
        self.max_memory_bytes = max_memory_bytes

    def entry_size(self, key: str, value: Any) -> int:
        return len(key) + len(json.dumps(value)) + ENTRY_OVERHEAD_BYTES

    def evict_until_fits(self, namespace: str, size_needed: int) -> None:
        namespace_data = self.cache.get(namespace, {})

        while self.max_memory_bytes < self.memory_used.get(namespace, 0) + size_needed:
            oldest_key = next(iter(namespace_data))
            entry = namespace_data.get(oldest_key)
            if entry:
                self.memory_used[namespace] -= entry.size

            del namespace_data[oldest_key]

    def update_ttl(self, namespace: str, key: str, ttl: float) -> bool:
        value = self.get_cache(namespace=namespace, key=key)

        if value is None:
            return False

        expires_at = time.time() + ttl

        self.cache[namespace][key].expires_at = expires_at

        return True

    def ttl_left(self, namespace: str, key: str) -> float | None:
        value = self.get_cache(namespace=namespace, key=key)

        if value is None:
            return None

        if value is not None and value.get("ttl_remaining") is not None:
            return float(value["ttl_remaining"])

        return -1

    def is_exist(self, namespace: str, key: str) -> bool:
        value = self.get_cache(namespace=namespace, key=key)
        if value is None:
            return False
        else:
            return True

    def put_cache(
        self, namespace: str, key: str, item: PutRequest
    ) -> dict[str, Any] | None:
        expires_at = None
        if item.ttl_seconds is not None:
            expires_at = time.time() + item.ttl_seconds

        size_entry = self.entry_size(key=key, value=item.value)
        if size_entry > self.max_memory_bytes:
            return None

        namespace_data = self.cache.get(namespace, {})
        entry = namespace_data.get(key)

        if entry is not None:
            self.memory_used[namespace] -= entry.size
            del namespace_data[key]

        self.evict_until_fits(namespace=namespace, size_needed=size_entry)

        self.cache.setdefault(namespace, {})[key] = CacheEntry(
            value=item.value, expires_at=expires_at, size=size_entry
        )
        self.memory_used[namespace] = self.memory_used.get(namespace, 0) + size_entry

        return {"stored": True, "expires_at": expires_at}

    def get_cache(self, namespace: str, key: str) -> dict[str, Any] | None:
        namespace_data = self.cache.get(namespace)
        if namespace_data is None or key not in namespace_data:
            return None

        entry = namespace_data[key]
        if entry.expires_at is not None and time.time() > entry.expires_at:
            del namespace_data[key]
            self.memory_used[namespace] -= entry.size
            return None

        if entry.expires_at is not None:
            return {
                "value": entry.value,
                "ttl_remaining": entry.expires_at - time.time(),
            }
        else:
            return {
                "value": entry.value,
                "ttl_remaining": None,
            }

    def delete_cache(self, namespace: str, key: str) -> bool:
        namespace_data = self.cache.get(namespace)
        if namespace_data is None or key not in namespace_data:
            return False

        entry = namespace_data[key]
        self.memory_used[namespace] -= entry.size
        del namespace_data[key]
        return True

    def clean_cache(self) -> None:
        for namespace, keys in list(self.cache.items()):
            for key, entry in list(keys.items()):
                if entry.expires_at is not None and entry.expires_at <= time.time():
                    self.memory_used[namespace] -= entry.size
                    del keys[key]
