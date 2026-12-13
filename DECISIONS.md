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

**Approach chosen:** an estimated size per entry, computed once on SET, plus a
running total per namespace.

**What's counted:** `len(key) + len(json.dumps(value)) + 50`.
- Key and value: their length as JSON text. Values arrive as JSON, so every
  value can be measured the same way (strings, numbers, nested objects).
- `ENTRY_OVERHEAD_BYTES = 50`: a fixed estimate for what every entry costs no
  matter its content (the `CacheEntry` object, `expires_at`, the dictionary
  slot). Without it, many tiny entries would look almost free.
- It's an estimate, not exact RAM. `sys.getsizeof` was rejected: for a dict or
  list it counts only the outer object, not what's inside, so a dict holding
  1 MB looks the same as one holding a short string.

**Running total:** `memory_used[namespace]` is updated on every change, so
checking "does it fit?" is O(1) instead of summing all keys on every SET.
The size is stored on each entry (`CacheEntry.size`) so it can be subtracted
when the key leaves: DELETE, expiry on read, background cleanup, eviction,
and when a key is overwritten.

**Eviction trigger:** on SET, when `memory_used + new size > max_memory_bytes`.
**How much to evict:** exactly enough — remove entries one by one until the new
entry fits (no extra free-space target yet).
**Which entry:** the oldest inserted (FIFO). Python dicts keep insertion order,
so the oldest key is `next(iter(namespace_data))`, O(1). Smarter policies come
in section 3.

**Order on SET (matters):**
1. If the key already exists, remove the old version and subtract its size.
2. Evict until the new entry fits.
3. Store the new entry and add its size.

Removing the old version *after* evicting caused two bugs while building this:
the old size was subtracted twice when the key being updated was also the
oldest, and unrelated keys were evicted because eviction still counted the old
version.

**Entry bigger than the whole limit:** rejected before touching anything —
`put_cache` returns `None` and the API answers 413. Otherwise eviction would
empty the namespace and still not fit.

**Limit:** each namespace has its own `max_memory_bytes` in its config
(default 1,000,000). See "Namespaces and Stats" below.

**Side effect:** an overwritten key is removed and re-inserted, so it moves to
the newest position (for LRU it counts as recently used).

**Known limitations:**
- The size is an estimate, not the real RAM used.
- `json.dumps` runs on every SET, so measuring costs time proportional to the
  value's size.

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

**Policies:** LRU, LFU and TTL, as an `EvictionPolicy` enum. The policy is part
of the namespace config, chosen once when the namespace is created (default
LRU), not per request. Each namespace can have a different one.

**Where it plugs in:** `put_cache` calls `evict_until_fits`, which removes keys
while the new entry doesn't fit. Inside the loop, a `match` on the policy picks
the next victim. The rest (subtract the size, delete the key) is the same for
all policies.

**Approach:** correct before fast. Each policy was first written with `min()`
over all keys (O(n) per eviction) and tested, then replaced by a fast structure
while the same tests kept passing.

| Policy | Structure | On read / write | Finding the victim |
|---|---|---|---|
| LRU | `OrderedDict` per namespace (`self.cache`) | O(1) | O(1) |
| LFU | `LFUShelves` per namespace: shelves by read count | O(1) | O(1) amortized |
| TTL | `heapq` list of `(expires_at, key)` per namespace | O(log n) on SET/EXPIRE | O(log n) amortized |

**LRU:** the namespace's dictionary is an `OrderedDict`. Every successful GET
calls `move_to_end(key)`, and a new or overwritten key is inserted at the end.
So the first key is always the one read longest ago: `next(iter(...))`. This is
the classic hash map + doubly linked list, which `OrderedDict` already is.

**LFU:** `LFUShelves` keeps `shelves`, a dict of read count → an `OrderedDict`
of the keys with that count, plus `min_count`, the lowest shelf that may have
keys.
- PUT → `add`: the key goes on shelf 0, and `min_count` becomes 0.
- GET → `touch`: the key moves from shelf `n` to shelf `n + 1`. If shelf `n`
  became empty and it was `min_count`, `min_count` goes up by 1.
- DELETE, expiry, cleanup, overwrite → `remove`: the key leaves its shelf.
- Eviction → `pop_last`: start at `min_count`, go up past empty shelves, take
  the first key there. A tie goes to the key that reached that shelf first.

`remove` doesn't update `min_count`, because it can't know where the next
occupied shelf is without searching. `pop_last` fixes it lazily, at eviction
time, only passing shelves that are empty.

**TTL:** a min-heap per namespace (`namespace_heap`) of `(expires_at, key)`,
so the key that expires soonest is always at the front. A pair is pushed on SET
with a TTL and on EXPIRE. Nothing is removed from the heap on DELETE or on a TTL
change. Instead, eviction pops pairs until it finds a valid one: the key is
still in the cache **and** its current `expires_at` equals the pair's time.
Old pairs are skipped and dropped (lazy deletion). Keys without a TTL never
enter the heap; if no valid pair is left, the first key in the namespace (the
least recently read) is evicted.

**Testing:** one shared scenario (`fill_three_keys`) where each policy has a
different correct victim (LRU → `a`, LFU → `b`, TTL → `c`), so a policy that
behaves like another one fails. Two more tests cover what the fast structures
added: TTL skips deleted and updated keys, and LFU still works after a DELETE.
Both were checked to fail when the skip / `remove` logic is broken.

**Known limitations:**
- All three structures are updated on every request, whatever the policy. Only
  the active policy's structure needs it.
- The TTL heap only shrinks when eviction pops from it, so with many DELETEs or
  EXPIREs it keeps old pairs. It could be rebuilt when old pairs pass half of it.
- LFU: a new key starts at 0 reads, so it is the first candidate for eviction,
  even if it would be read a lot. There is no time decay yet: a key read 1,000
  times last week stays ahead of a key read 10 times today.
- EXISTS, TTL and EXPIRE go through `get_cache`, so they count as reads for LRU
  and LFU.

---

## Namespaces and Stats (Milestone 5)

**A namespace must be created before use.** `POST /namespaces/{namespace}` with
a config body → 201, or 409 if it already exists. A PUT to a namespace that was
never created returns 404. The PDF doesn't say either way; we chose this so a
typo like `usres` doesn't silently create a namespace with no settings. GET,
DELETE, EXISTS, TTL and EXPIRE on such a namespace already return 404, because
nothing is stored there.

**Config (`NamespaceConfig`), all fields optional:**

| Field | Default | Used in |
|---|---|---|
| `eviction_policy` | `LRU` | the `match` in `evict_until_fits` |
| `max_memory_bytes` | `1_000_000` | the size check in `put_cache` and the eviction loop |
| `max_keys` | `None` (no limit) | the eviction loop |
| `default_ttl_seconds` | `None` (never expires) | `put_cache`, only when the client sends no `ttl_seconds` |

**Where per-namespace data lives:** one dictionary per kind of data, all keyed
by namespace name: `namespaces` (config), `stats` (counters), `cache` (keys),
`memory_used`, `namespace_shelf` (LFU) and `namespace_heap` (TTL). `cache`
stays only for keys and values, so settings never mix with data.

**`max_keys`:** reaching the limit evicts a key by the namespace's policy, the
same way as the memory limit, instead of rejecting the PUT. A cache should make
room for new data. The PDF only lists the field, without the behavior.

**Stats:** `NamespaceStats` holds 4 counters per namespace, created with the
namespace:
- `hit_count` / `miss_count`: in `get_cache`. Found → hit. Missing or expired →
  miss.
- `ttl_expired`: an expired key removed, on read or by the background sweep.
- `memory_pressure`: a key removed by `evict_until_fits`.

`GET /namespaces/{namespace}/stats` returns the PDF's format. `keys`,
`memory_bytes` and `memory_limit_bytes` come from data that already exists.
`hit_rate` = hits ÷ (hits + misses), and `0.0` when there were no reads yet, to
avoid dividing by zero. `GET /namespaces` returns
`{"namespaces": {name: stats}}`.

**Delete and flush:**
- `DELETE /namespaces/{namespace}` → 204: removes the namespace from all six
  dictionaries. It uses `.pop(namespace, None)`, because a namespace that never
  had a PUT isn't in `cache`, `memory_used`, `namespace_shelf` or
  `namespace_heap` yet.
- `POST /namespaces/{namespace}/flush` → 204: removes only the keys (`cache`,
  `memory_used`, `namespace_shelf`, `namespace_heap`). The config and the
  counters stay: flush clears data, and the counters are the namespace's
  history.
- Both return 404 for a namespace that doesn't exist.

**Testing:** stats accuracy (every counter and `hit_rate` in one scenario),
two namespaces with different limits and policies in the same store, default
TTL and `max_keys`, and the namespace calls over HTTP (201/409, PUT → 404,
flush, delete). The store tests use a `make_store` helper that creates the
namespaces first.

**Known limitations:**
- The PDF's "last reset time" isn't implemented, and there is no endpoint to
  reset the counters.
- A namespace's config can't be changed after it's created.
- Evictions because of `max_keys` are counted as `memory_pressure`; there is no
  separate reason for them.
- EXISTS, TTL and EXPIRE go through `get_cache`, so they count as hits and
  misses too.
- Config values aren't validated: a negative `max_memory_bytes` or
  `default_ttl_seconds` is accepted.

---

## 4. Concurrency Handling

Not decided yet.

---

## 5. One Thing I Would Do Differently With More Time

To fill in at the end.
