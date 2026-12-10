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

Not decided yet (milestone 2).

---

## 3. Data Structures for Eviction

Not decided yet (milestone 4).

---

## 4. Concurrency Handling

Not decided yet.

---

## 5. One Thing I Would Do Differently With More Time

To fill in at the end.
