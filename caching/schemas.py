from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel


class PutRequest(BaseModel):
    value: Any
    ttl_seconds: int | None = None


@dataclass
class CacheEntry:
    value: Any
    size: int
    expires_at: float | None = None
