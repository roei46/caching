from typing import Any

from caching.schemas import PutRequest


class CacheStore:
    def __init__(self) -> None:
        self.cache: dict[str, dict[str, Any]] = {}

    def put_cache(self, namespace: str, key: str, item: PutRequest) -> dict[str, Any]:
        self.cache.setdefault(namespace, {})[key] = item.value
        return {"stored": True, "expires_at": None}

    def get_cache(self, namespace: str, key: str) -> dict[str, Any] | None:
        namespace_data = self.cache.get(namespace)

        if namespace_data is None or key not in namespace_data:
            return None
        else:
            return {"value": namespace_data[key], "ttl_remaining": None}

    def delete_cache(self, namespace: str, key: str) -> bool:
        namespace_data = self.cache.get(namespace)
        if namespace_data is None or key not in namespace_data:
            return False

        del namespace_data[key]
        return True
