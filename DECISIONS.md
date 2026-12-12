# Design Decisions

## 0. Basic Storage (Milestone 1)

**Layout:** a dictionary of dictionaries, `namespace → key → value`
(`dict[str, dict[str, Any]]`). Lookup by namespace and key is O(1), and two
namespaces can hold the same key without touching each other.

**Cache logic is separate from HTTP:** `CacheStore` (`caching/store.py`) holds the
data and knows nothing about HTTP. The routes in `caching/main.py` call it and turn
its answers into status codes (404 etc.).
Why: the logic can be tested directly without a server, and later each namespace
gets its own state (limits, policy, stats) that belongs in a class.

**Request body:** validated with a Pydantic model, `PutRequest`
(`value: Any`, `ttl_seconds: int | None = None`). A body without `value`, or with a
non-integer `ttl_seconds`, is rejected with 422 before our code runs. Only `value`
is stored; `ttl_seconds` is accepted but not used yet.

**Namespace creation:** a namespace is created on the first PUT to it
(`setdefault`). Simplest for now; to revisit when namespaces get their own
configuration (create endpoint with eviction policy, max memory, default TTL).

**Missing key:**
- `get` returns `None` when the key or namespace is missing → the route returns 404.
- `delete` returns `False` when the key is missing → the route returns 404.

**Known limitation:** a client may store `null` as a value (`{"value": null}`).
A GET for that key then looks the same as a missing key and returns 404. Options
for later: raise a dedicated "not found" error instead of returning `None`, or
reject `null` values.

**Responses:** follow the shapes in the assignment
(`{"stored": true, "expires_at": ...}`, `{"value": ..., "ttl_remaining": ...}`).
`expires_at` and `ttl_remaining` are `null` until TTL is implemented.

---

## 1. Memory Tracking Strategy

Not decided yet (milestone 3).

---

## 2. TTL Expiration Strategy

**Approach chosen:** Hybrid — lazy expiration on read + active background cleanup.

- **Lazy:** every read goes through `get_cache`, which compares `expires_at` with
  now. An expired key is deleted on the spot and treated as missing (404).
  EXISTS, TTL and EXPIRE all use `get_cache`, so they never see an expired key.
- **Active:** a background task (`run_cleanup` in `main.py`) calls
  `store.clean_cache()` every 5 seconds. It is started and stopped with the
  server through a FastAPI lifespan dependency.

**Why:** lazy alone never frees a key that nobody reads again, so memory leaks.
Active alone can return an expired key in the gap between two sweeps. Together,
reads are always correct and leftover memory is freed within about 5 seconds.

**Orphaned keys:** keys that expire and are never read again are removed by the
background sweep.

**How time is stored:** on SET, `ttl_seconds` (a duration) is turned once into
`expires_at = now + ttl_seconds` (a moment). On every read, `ttl_remaining =
expires_at - now`. A key saved without a TTL has `expires_at = None` and never
expires.

**API choices (the PDF gives no URLs for these):**
- `GET /cache/{namespace}/{key}/exists` → `{"exists": true|false}`, always 200.
- `GET /cache/{namespace}/{key}/ttl` → seconds left, `-1` if the key has no TTL
  (same convention as Redis), 404 if the key doesn't exist.
- `POST /cache/{namespace}/{key}/expire?ttl_seconds=60` → replaces the expiry
  with `now + 60` (also gives a TTL to a key that had none), 404 if missing.

**Testing:** tests replace `time.time` with a fake clock (`monkeypatch`), so
"300 seconds later" runs instantly. The background loop is tested through the
running app with a shortened sleep.

**Known limitations:**
- The sweep scans every key, O(n) every 5 seconds. With millions of keys this
  is slow; Redis instead samples a few random keys with a TTL each round.
- `time.time()` is wall-clock time and can jump if the system clock is changed.
  `time.monotonic()` would be safer for durations.
- `ttl_seconds` is not validated yet: 0 or negative values are accepted.
- The sweep and the request handlers can touch the same dictionary at the same
  time; there is no lock yet (see section 4).

---

## 3. Data Structures for Eviction

Not decided yet (milestone 4).

---

## 4. Concurrency Handling

Not decided yet.

---

## 5. One Thing I Would Do Differently With More Time

To fill in at the end.
