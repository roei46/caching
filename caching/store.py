import heapq
import json
import threading
import time
from collections import OrderedDict
from fnmatch import fnmatchcase
from typing import Any

from caching.schemas import (
    CacheEntry,
    EvictionPolicy,
    NamespaceConfig,
    NamespaceStats,
    PutRequest,
)

ENTRY_OVERHEAD_BYTES = 50


class LFUShelves:
    def __init__(self) -> None:
        self.shelves: dict[int, OrderedDict[str, None]] = {}
        self.min_count = 0

    def add(self, key: str) -> None:
        self.shelves.setdefault(0, OrderedDict())[key] = None
        self.min_count = 0

    def touch(self, key: str, old_count: int) -> None:
        del self.shelves[old_count][key]
        if not self.shelves[old_count] and self.min_count == old_count:
            self.min_count = old_count + 1

        self.shelves.setdefault(old_count + 1, OrderedDict())[key] = None

    def remove(self, key: str, old_count: int) -> None:
        del self.shelves[old_count][key]

    def pop_last(self) -> str:
        while self.shelves and not self.shelves.get(self.min_count):
            self.min_count += 1

        pop_least = next(iter(self.shelves[self.min_count]))
        del self.shelves[self.min_count][pop_least]
        return pop_least


class CacheStore:
    def __init__(
        self,
        max_memory_bytes: int = 1_000_000,
        policy: EvictionPolicy = EvictionPolicy.LFU,
    ) -> None:
        self.cache: dict[str, OrderedDict[str, CacheEntry]] = {}
        self.memory_used: dict[str, int] = {}
        self.namespace_shelf: dict[str, LFUShelves] = {}
        self.namespace_heap: dict[str, list[tuple[float, str]]] = {}
        self.namespaces: dict[str, NamespaceConfig] = {}
        self.stats: dict[str, NamespaceStats] = {}
        self.lock = threading.RLock()

    def get_or_set(
        self, namespace: str, key: str, item: PutRequest
    ) -> dict[str, Any] | None:
        with self.lock:
            value = self.get_cache(namespace=namespace, key=key)
            if value is None:
                result = self.put_cache(namespace=namespace, key=key, item=item)
                if result is None:
                    return None
                else:
                    return {"value": item.value, "from_cache": False}
            else:
                return {"value": value["value"], "from_cache": True}

    def get_keys(
        self, namespace: str, pattern: str = "*", limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        with self.lock:
            value = self.cache.get(namespace, OrderedDict())
            filtered_names = sorted(
                [name for name in value if fnmatchcase(name, pattern)]
            )
            total = len(filtered_names)
            page = filtered_names[offset : offset + limit]

            return {"keys": page, "total": total}

    def set_many(self, namespace: str, items: dict[str, PutRequest]) -> bool:
        with self.lock:
            size_needed = 0

            for key, item in items.items():
                size_entry = self.entry_size(key=key, value=item.value)
                size_needed += size_entry

            if self.namespaces[namespace].max_memory_bytes < size_needed:
                return False

            max_keys = self.namespaces[namespace].max_keys

            if max_keys is not None and max_keys < len(items):
                return False

            for key in items:
                self.delete_cache(namespace=namespace, key=key)

            self.evict_until_fits(
                namespace=namespace, size_needed=size_needed, keys_needed=len(items)
            )

            for key, item in items.items():
                self.put_cache(namespace=namespace, key=key, item=item)

            return True

    def delete_many(self, namespace: str, keys: list[str]) -> int:
        with self.lock:
            result: int = 0

            for key in keys:
                value = self.delete_cache(namespace=namespace, key=key)
                if value:
                    result += 1

            return result

    def get_many(self, namespace: str, keys: list[str]) -> dict[str, dict[str, Any]]:
        with self.lock:
            result: dict[str, dict[str, Any]] = {}

            for key in keys:
                value = self.get_cache(namespace=namespace, key=key)
                if value is not None:
                    result[key] = {"value": value["value"], "found": True}
                else:
                    result[key] = {"value": None, "found": False}

            return result

    def flush_namespace(self, namespace: str) -> bool:
        with self.lock:
            if namespace not in self.namespaces:
                return False

            self.namespace_shelf.pop(namespace, None)
            self.namespace_heap.pop(namespace, None)
            self.memory_used.pop(namespace, None)
            self.cache.pop(namespace, None)

            return True

    def delete_namespace(self, namespace: str) -> bool:
        with self.lock:
            if namespace not in self.namespaces:
                return False

            self.namespaces.pop(namespace, None)
            self.namespace_shelf.pop(namespace, None)
            self.stats.pop(namespace, None)
            self.namespace_heap.pop(namespace, None)
            self.memory_used.pop(namespace, None)
            self.cache.pop(namespace, None)

            return True

    def list_namespaces(self) -> dict[str, Any]:
        with self.lock:
            result: dict[str, Any] = {}

            for item in self.namespaces:
                result[item] = self.get_stats(item)

            return result

    def get_stats(self, namespace: str) -> dict[str, Any] | None:
        with self.lock:
            if namespace not in self.namespaces:
                return None

            stats = self.stats[namespace]
            total = stats.hit_count + stats.miss_count
            hit_rate = stats.hit_count / total if total > 0 else 0.0

            return {
                "keys": len(self.cache.get(namespace, {})),
                "memory_bytes": self.memory_used.get(namespace, 0),
                "memory_limit_bytes": self.namespaces[namespace].max_memory_bytes,
                "hit_count": stats.hit_count,
                "miss_count": stats.miss_count,
                "hit_rate": hit_rate,
                "evictions": {
                    "ttl_expired": stats.ttl_expired,
                    "memory_pressure": stats.memory_pressure,
                },
            }

    def create_namespace(self, namespace: str, config: NamespaceConfig) -> bool:
        with self.lock:
            if namespace in self.namespaces:
                return False
            else:
                self.namespaces[namespace] = config
                self.stats[namespace] = NamespaceStats()
                return True

    def ttl(self, namespace: str, namespace_data: dict[str, CacheEntry]) -> str:
        while self.namespace_heap.get(namespace, []):
            expires_at, key = heapq.heappop(self.namespace_heap.get(namespace, []))
            entry = namespace_data.get(key)
            if entry is not None and entry.expires_at == expires_at:
                return key

        return next(iter(namespace_data))

    def lru(self, namespace_data: dict[str, CacheEntry]) -> str:
        return next(iter(namespace_data))

    def entry_size(self, key: str, value: Any) -> int:
        return len(key) + len(json.dumps(value)) + ENTRY_OVERHEAD_BYTES

    def evict_until_fits(
        self,
        namespace: str,
        size_needed: int,
        keys_needed: int = 1,
    ) -> None:
        namespace_data = self.cache.get(namespace, OrderedDict())
        namespace_config = self.namespaces[namespace]

        while namespace_config.max_memory_bytes < self.memory_used.get(
            namespace, 0
        ) + size_needed or (
            namespace_config.max_keys is not None
            and namespace_config.max_keys < len(namespace_data) + keys_needed
        ):
            match namespace_config.eviction_policy:
                case EvictionPolicy.LRU:
                    oldest_key = self.lru(namespace_data)
                case EvictionPolicy.LFU:
                    oldest_key = self.namespace_shelf.setdefault(
                        namespace, LFUShelves()
                    ).pop_last()
                case EvictionPolicy.TTL:
                    oldest_key = self.ttl(namespace, namespace_data)

            entry = namespace_data.get(oldest_key)
            if entry:
                self.memory_used[namespace] -= entry.size

            self.stats[namespace].memory_pressure += 1
            del namespace_data[oldest_key]

    def update_ttl(self, namespace: str, key: str, ttl: float) -> bool:
        with self.lock:
            value = self.get_cache(namespace=namespace, key=key)

            if value is None:
                return False

            expires_at = time.time() + ttl

            self.cache[namespace][key].expires_at = expires_at
            self.cache[namespace][key].full_ttl = ttl
            self.cache[namespace][key].refresh_pending = False
            heapq.heappush(
                self.namespace_heap.setdefault(namespace, []), (expires_at, key)
            )

            return True

    def ttl_left(self, namespace: str, key: str) -> float | None:
        with self.lock:
            value = self.get_cache(namespace=namespace, key=key)
            if value is None:
                return None

            if value.get("ttl_remaining") is not None:
                return float(value["ttl_remaining"])

            return -1

    def is_exist(self, namespace: str, key: str) -> bool:
        with self.lock:
            value = self.get_cache(namespace=namespace, key=key)
            if value is None:
                return False
            else:
                return True

    def put_cache(
        self, namespace: str, key: str, item: PutRequest
    ) -> dict[str, Any] | None:
        with self.lock:
            namespace_config = self.namespaces[namespace]

            expires_at = None
            full_ttl = None
            if item.ttl_seconds is not None:
                expires_at = time.time() + item.ttl_seconds
                full_ttl = item.ttl_seconds
            elif namespace_config.default_ttl_seconds is not None:
                expires_at = time.time() + namespace_config.default_ttl_seconds
                full_ttl = namespace_config.default_ttl_seconds

            size_entry = self.entry_size(key=key, value=item.value)
            if size_entry > namespace_config.max_memory_bytes:
                return None

            namespace_data = self.cache.get(namespace, OrderedDict())
            entry = namespace_data.get(key)

            if entry is not None:
                self.namespace_shelf.setdefault(namespace, LFUShelves()).remove(
                    key, entry.access_count
                )
                self.memory_used[namespace] -= entry.size
                del namespace_data[key]

            self.evict_until_fits(namespace=namespace, size_needed=size_entry)
            self.namespace_shelf.setdefault(namespace, LFUShelves()).add(key)

            self.cache.setdefault(namespace, OrderedDict())[key] = CacheEntry(
                value=item.value,
                expires_at=expires_at,
                size=size_entry,
                created_at=time.time(),
                last_accessed=time.time(),
                access_count=0,
                full_ttl=full_ttl,
            )
            self.memory_used[namespace] = (
                self.memory_used.get(namespace, 0) + size_entry
            )
            if expires_at is not None:
                heapq.heappush(
                    self.namespace_heap.setdefault(namespace, []), (expires_at, key)
                )
            return {"stored": True, "expires_at": expires_at}

    def get_cache(self, namespace: str, key: str) -> dict[str, Any] | None:
        with self.lock:
            namespace_data = self.cache.get(namespace)
            if namespace_data is None or key not in namespace_data:
                if namespace in self.stats:
                    self.stats[namespace].miss_count += 1
                return None

            entry = namespace_data[key]
            if entry.expires_at is not None and time.time() > entry.expires_at:
                self.namespace_shelf.setdefault(namespace, LFUShelves()).remove(
                    key, entry.access_count
                )
                del namespace_data[key]
                self.memory_used[namespace] -= entry.size
                self.stats[namespace].miss_count += 1
                self.stats[namespace].ttl_expired += 1
                return None

            self.namespace_shelf.setdefault(namespace, LFUShelves()).touch(
                key=key, old_count=entry.access_count
            )
            entry.last_accessed = time.time()
            entry.access_count += 1
            namespace_data.move_to_end(key)
            self.stats[namespace].hit_count += 1

            if entry.expires_at is not None:
                time_left = entry.expires_at - time.time()
                if (
                    entry.full_ttl is not None
                    and time_left
                    < entry.full_ttl * self.namespaces[namespace].refresh_threshold
                    and not entry.refresh_pending
                ):
                    entry.refresh_pending = True
                    return {
                        "value": entry.value,
                        "ttl_remaining": time_left,
                        "refresh": True,
                    }
                else:
                    return {
                        "value": entry.value,
                        "ttl_remaining": time_left,
                        "refresh": False,
                    }
            else:
                return {
                    "value": entry.value,
                    "ttl_remaining": None,
                    "refresh": False,
                }

    def delete_cache(self, namespace: str, key: str) -> bool:
        with self.lock:
            namespace_data = self.cache.get(namespace)
            if namespace_data is None or key not in namespace_data:
                return False

            entry = namespace_data[key]
            self.memory_used[namespace] -= entry.size
            self.namespace_shelf.setdefault(namespace, LFUShelves()).remove(
                key, entry.access_count
            )
            del namespace_data[key]
            return True

    def clean_cache(self) -> None:
        with self.lock:
            for namespace, keys in list(self.cache.items()):
                for key, entry in list(keys.items()):
                    if entry.expires_at is not None and entry.expires_at <= time.time():
                        self.stats[namespace].ttl_expired += 1
                        self.memory_used[namespace] -= entry.size
                        self.namespace_shelf.setdefault(namespace, LFUShelves()).remove(
                            key, entry.access_count
                        )
                        del keys[key]
