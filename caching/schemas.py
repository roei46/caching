from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel


class PutRequest(BaseModel):
    value: Any
    ttl_seconds: int | None = None


@dataclass
class CacheEntry:
    value: Any
    size: int
    last_accessed: float
    access_count: int
    created_at: float
    expires_at: float | None = None


class EvictionPolicy(StrEnum):
    LRU = "lru"
    LFU = "lfu"
    TTL = "ttl"
