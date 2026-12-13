import asyncio
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Depends, FastAPI, HTTPException

from caching.schemas import NamespaceConfig, PutRequest
from caching.store import CacheStore

store = CacheStore()


async def lifespan() -> AsyncIterator[None]:
    task = asyncio.create_task(run_cleanup())
    yield
    task.cancel()


app = FastAPI(dependencies=[Depends(lifespan, scope="lifespan")])


@app.post("/namespaces/{namespace}/flush", status_code=204)
def flush_namespace(namespace: str) -> None:
    value = store.flush_namespace(namespace=namespace)
    if not value:
        raise HTTPException(status_code=404, detail="namespace not found")

    return None


@app.delete("/namespaces/{namespace}", status_code=204)
def delete_namespace(namespace: str) -> None:
    value = store.delete_namespace(namespace=namespace)
    if not value:
        raise HTTPException(status_code=404, detail="namespace not found")

    return None


@app.get("/namespaces", status_code=200)
def get_all_namespace() -> dict[str, Any]:
    value = store.list_namespaces()

    return {"namespaces": value}


@app.post("/namespaces/{namespace}", status_code=201)
def create_namespace(namespace: str, item: NamespaceConfig) -> dict[str, Any]:
    value = store.create_namespace(namespace=namespace, config=item)
    if not value:
        raise HTTPException(status_code=409, detail="namespace already exists")

    return {"created": True}


@app.get("/namespaces/{namespace}/stats", status_code=200)
def get_namespace(namespace: str) -> dict[str, Any]:

    value = store.get_stats(namespace=namespace)
    if not value:
        raise HTTPException(status_code=404, detail="namespace not found")

    return value


@app.post("/cache/{namespace}/{key}/expire", status_code=200)
def change_ttl(namespace: str, key: str, ttl_seconds: int) -> dict[str, Any]:
    value = store.update_ttl(namespace=namespace, key=key, ttl=float(ttl_seconds))

    if not value:
        raise HTTPException(status_code=404, detail="Key not found")

    return {"updated": True}


@app.get("/cache/{namespace}/{key}/ttl", status_code=200)
def get_ttl(namespace: str, key: str) -> dict[str, Any]:
    value = store.ttl_left(namespace=namespace, key=key)

    if value is None:
        raise HTTPException(status_code=404, detail="Key not found")
    return {"ttl_remaining": value}


@app.get("/cache/{namespace}/{key}/exists", status_code=200)
def is_exist(namespace: str, key: str) -> dict[str, Any]:
    value = store.is_exist(namespace=namespace, key=key)

    return {"exists": value}


@app.put("/cache/{namespace}/{key}", status_code=201)
def put_cache(namespace: str, key: str, item: PutRequest) -> dict[str, Any]:

    if namespace not in store.namespaces:
        raise HTTPException(status_code=404, detail="namespace not found")

    value = store.put_cache(namespace=namespace, key=key, item=item)

    if value is None:
        raise HTTPException(status_code=413, detail="too large")
    else:
        return value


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


async def run_cleanup() -> None:
    while True:
        await asyncio.sleep(5)
        store.clean_cache()
