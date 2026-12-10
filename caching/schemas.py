from typing import Any

from pydantic import BaseModel


class PutRequest(BaseModel):
    value: Any
    ttl_seconds: int | None = None
