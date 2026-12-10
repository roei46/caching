from typing import Any

from fastapi import FastAPI, HTTPException

from caching.schemas import PutRequest
from caching.store import CacheStore

app = FastAPI()

store = CacheStore()


@app.put("/cache/{namespace}/{key}", status_code=201)
def put_cache(namespace: str, key: str, item: PutRequest) -> dict[str, Any]:

    return store.put_cache(namespace=namespace, key=key, item=item)


@app.get("/cache/{namespace}/{key}", status_code=200)
def get_cache(namespace: str, key: str) -> dict[str, Any]:

    namespace_data = store.get_cache(namespace=namespace, key=key)

    if namespace_data is None:
        raise HTTPException(status_code=404, detail="Key not found")

    return namespace_data


@app.delete("/cache/{namespace}/{key}", status_code=204)
def delete_cache(namespace: str, key: str) -> None:

    is_valid = store.delete_cache(namespace=namespace, key=key)

    if not is_valid:
        raise HTTPException(status_code=404, detail="Key not found")
