from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel


class PutRequest(BaseModel):
    value: Any
    ttl_seconds: int | None = None


class KeysRequest(BaseModel):
    keys: list[str]


class MSetRequest(BaseModel):
    items: dict[str, PutRequest]


@dataclass
class CacheEntry:
    value: Any
    size: int
    last_accessed: float
    access_count: int
    created_at: float
    expires_at: float | None = None
    full_ttl: float | None = None
    refresh_pending: bool = False


class EvictionPolicy(StrEnum):
    LRU = "lru"
    LFU = "lfu"
    TTL = "ttl"


@dataclass
class NamespaceConfig:
    eviction_policy: EvictionPolicy = EvictionPolicy.LRU
    max_memory_bytes: int = 1_000_000
    max_keys: int | None = None
    default_ttl_seconds: int | None = None
    refresh_threshold: float = 0.2


@dataclass
class NamespaceStats:
    hit_count: int = 0
    miss_count: int = 0
    ttl_expired: int = 0
    memory_pressure: int = 0
