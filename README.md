# Cache Service

An in-memory cache service built with FastAPI. Keys live in **namespaces**, and
each namespace has its own settings: eviction policy, memory limit, key limit
and default TTL. It also supports TTL, bulk operations, KEYS with a pattern and
paging, get-or-set (cache-aside), refresh-ahead and per-namespace stats.

The data is in memory only: a restart clears it.

## How to run

**With Docker:**
```bash
docker compose up --build
```
The service listens on `http://localhost:8000`. Interactive API docs are at
`http://localhost:8000/docs`.

**Locally** (Python 3.11+ and [Poetry](https://python-poetry.org/)):
```bash
poetry install
poetry run uvicorn caching.main:app --port 8000
```

Run it with **one worker** only. The cache lives in the process's memory, so
each extra worker would have its own separate cache.

## How to run the tests

```bash
poetry run pytest
```

Type checks and lint:
```bash
poetry run mypy caching tests
poetry run ruff check caching tests
```

## Eviction policies

Each namespace picks one when it's created (default `lru`). Eviction runs when
a new entry doesn't fit in `max_memory_bytes`, or when the namespace already
has `max_keys` keys.

| Policy | Evicts | Structure | Cost |
|---|---|---|---|
| `lru` | the key read longest ago | `OrderedDict` | O(1) |
| `lfu` | the key read the fewest times | shelves by read count | O(1) |
| `ttl` | the key that expires soonest | min-heap of `(expires_at, key)` | O(log n) |

Details and trade-offs are in [DECISIONS.md](DECISIONS.md).

## Example API calls

**Create a namespace** (all fields optional):
```bash
curl -X POST localhost:8000/namespaces/users \
  -H 'Content-Type: application/json' \
  -d '{"eviction_policy": "lfu", "max_memory_bytes": 1000000, "max_keys": 10000, "default_ttl_seconds": 3600}'
# 201 {"created": true}        409 if it already exists
```

**SET / GET / DELETE:**
```bash
curl -X PUT localhost:8000/cache/users/user:1 \
  -H 'Content-Type: application/json' \
  -d '{"value": {"name": "Dana"}, "ttl_seconds": 300}'
# 201 {"stored": true, "expires_at": 1797530280.35}
# 404 if the namespace wasn't created, 413 if the value is bigger than the namespace's limit

curl localhost:8000/cache/users/user:1
# 200 {"value": {"name": "Dana"}, "ttl_remaining": 299.99, "refresh": false}
# 404 if the key is missing or expired

curl -X DELETE localhost:8000/cache/users/user:1
# 204, or 404 if the key is missing
```

**EXISTS / TTL / EXPIRE:**
```bash
curl localhost:8000/cache/users/user:1/exists
# 200 {"exists": true}

curl localhost:8000/cache/users/user:1/ttl
# 200 {"ttl_remaining": 299.99}     -1 if the key has no TTL, 404 if missing

curl -X POST 'localhost:8000/cache/users/user:1/expire?ttl_seconds=60'
# 200 {"updated": true}
```

**Bulk operations:**
```bash
curl -X POST localhost:8000/cache/users/_mset \
  -H 'Content-Type: application/json' \
  -d '{"items": {"user:2": {"value": "b"}, "user:3": {"value": "c", "ttl_seconds": 60}}}'
# 201 {"stored": true}        413 if the whole batch can't fit (nothing is stored)

curl -X POST localhost:8000/cache/users/_mget \
  -H 'Content-Type: application/json' \
  -d '{"keys": ["user:1", "user:9"]}'
# 200 {"results": {"user:1": {"value": {"name": "Dana"}, "found": true},
#                  "user:9": {"value": null, "found": false}}}

curl -X POST localhost:8000/cache/users/_mdelete \
  -H 'Content-Type: application/json' \
  -d '{"keys": ["user:2", "user:9"]}'
# 200 {"deleted": 1}
```

**KEYS** (glob pattern, sorted, paged with `limit` and `offset`):
```bash
curl 'localhost:8000/namespaces/users/keys?pattern=user:*&limit=2&offset=0'
# 200 {"keys": ["user:1", "user:2"], "total": 3}
```

**Get-or-set (cache-aside):** returns the stored value, or stores the one sent.
```bash
curl -X POST localhost:8000/cache/users/user:4/get-or-set \
  -H 'Content-Type: application/json' \
  -d '{"value": "d"}'
# 200 {"value": "d", "from_cache": false}     the next call returns from_cache: true
```

**Refresh-ahead:** when a key has less than `refresh_threshold` (default 20%)
of its TTL left, the first GET that sees it returns `"refresh": true`. That
client should fetch a fresh value and PUT it. Everyone else keeps getting the
current value with `"refresh": false`.

**Namespaces:**
```bash
curl localhost:8000/namespaces/users/stats
# 200 {"keys": 2, "memory_bytes": 131, "memory_limit_bytes": 1000000,
#      "hit_count": 5, "miss_count": 2, "hit_rate": 0.714,
#      "evictions": {"ttl_expired": 0, "memory_pressure": 0}}

curl localhost:8000/namespaces                   # all namespaces with their stats
curl -X POST localhost:8000/namespaces/users/flush   # 204, removes the keys, keeps config and stats
curl -X DELETE localhost:8000/namespaces/users       # 204, removes everything
```

## More

- [DECISIONS.md](DECISIONS.md): design decisions, trade-offs and known limitations.
- [AI_USAGE.md](AI_USAGE.md): how AI tools were used in this project.
