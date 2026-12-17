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
- The sweep holds the store's lock while it scans every key, so requests wait
  for it (see section 4).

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
| `refresh_threshold` | `0.2` | refresh-ahead in `get_cache` (see Milestone 6) |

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

## Bulk Operations, KEYS and Cache Patterns (Milestone 6)

**URLs (the PDF gives none):**

| Call | Request | Response |
|---|---|---|
| MSET | `POST /cache/{ns}/_mset`, body `{"items": {key: {"value", "ttl_seconds"}}}` | 201 `{"stored": true}`, 413 if the batch can't fit |
| MGET | `POST /cache/{ns}/_mget`, body `{"keys": [...]}` | `{"results": {key: {"value", "found"}}}` |
| MDELETE | `POST /cache/{ns}/_mdelete`, body `{"keys": [...]}` | `{"deleted": n}`, the number of keys that existed |
| KEYS | `GET /namespaces/{ns}/keys?pattern=user:*&limit=100&offset=0` | `{"keys": [...], "total": n}` |
| Get-or-set | `POST /cache/{ns}/{key}/get-or-set`, body like PUT | `{"value", "from_cache"}`, 413 if too large |

All of them return 404 for a namespace that was never created.
- MGET and MDELETE use POST with a body, not GET with the keys in the URL: a
  long list of keys doesn't fit well in a URL. The `_` prefix marks an action
  on the namespace, not a key (the same convention as Elasticsearch's `_mget`).
- MGET returns `found` next to each value, because a stored value can be
  `null`. Every key counts as a hit or a miss in the stats.

**MSET is atomic, all or nothing.** `set_many` works in this order:
1. Sum the sizes of all the new entries.
2. If the total is bigger than `max_memory_bytes`, or there are more keys than
   `max_keys`, return `False` (→ 413) before changing anything.
3. Remove the old versions of keys in the batch that already exist.
4. Evict once, for the whole batch (`evict_until_fits` with `size_needed` = the
   total and `keys_needed` = the number of keys).
5. Store every entry with `put_cache`. Each one already fits, so none of them
   evicts.

Why not a loop of PUTs: tested under LFU, a new key starts at 0 reads, so the
second PUT of the batch evicted the first key of the same batch. A failure in
the middle would also leave half the batch stored. Because the whole method
runs under the store's lock, no other request can see half a batch.

**KEYS:** the pattern is a glob, matched with `fnmatchcase` (`*` = any text,
`?` = one character, case-sensitive), default `*`. Paging uses `limit` (default
100) and `offset`. The matching names are **sorted** before the page is cut:
the namespace's own order changes on every GET (LRU's `move_to_end`), so
between page 1 and page 2 a read could move a key and the client would miss
it. `total` tells the client when to stop. KEYS is under `/namespaces/...`
because it lists a namespace, and `/cache/{ns}/{key}` already belongs to keys.

**Get-or-set (cache-aside):** one call instead of a GET and, on a miss, a PUT.
The server can't load data itself (it doesn't know where the data comes from),
so the client sends the value it would store. If the key exists, the stored
value comes back and isn't overwritten (`from_cache: true`); if not, the sent
value is stored (`from_cache: false`). It reads with `get_cache`, not
`is_exist`, so a hit is counted once and LFU moves the key one shelf. It runs
under the lock, so two calls for the same missing key store only the first
value. It suits values that are cheap to send; for expensive ones the client
should still do GET, then load, then PUT.

**Refresh-ahead:** when a key with a TTL is read with less than
`refresh_threshold` (default 20%) of its full TTL left, the GET response
includes `"refresh": true`. The client that gets it fetches a fresh value from
its own source and stores it with PUT (or EXPIRE). The key gets new time
before it expires, so a popular key never reaches a moment where every reader
misses and goes to the database at once. Everyone else keeps getting the
current value.
- **A flag, not a server-side refresh:** the server doesn't know where the data
  comes from. Refreshing on the server would need a registered loader (a URL to
  call), a lot more code, and failure handling.
- **Only one reader is told:** `CacheEntry.refresh_pending` becomes `True` with
  the first flag, so not every reader refreshes the same key. PUT creates a new
  entry (back to `False`); EXPIRE resets it.
- **`full_ttl` is stored on the entry:** the threshold is a percentage of the
  key's full TTL. `expires_at - created_at` can't be used, because EXPIRE
  changes `expires_at` and not `created_at`. `full_ttl` is set by `put_cache`
  (the client's TTL, or the namespace's default) and by `update_ttl`.
- A percentage, not a fixed number of seconds, so it fits every TTL: a fixed
  20 seconds would flag a key with a 10-second TTL from the moment it's saved.

**Testing:** atomic MSET under LFU, checked to fail when MSET is a loop of PUTs;
a too-big batch leaves the namespace unchanged; MGET/MDELETE with a missing key
(and the hit/miss counts); KEYS paging, checked to fail without sorting;
get-or-set (missing, existing, too large); refresh-ahead with a fake clock
(no flag at 50 seconds left, a flag for the first reader at 15, none for the
second, a flag again after EXPIRE), checked to fail without `refresh_pending`;
and all the new routes over HTTP.

**Known limitations:**
- KEYS scans and sorts every key in the namespace on every call, O(n log n).
  Redis uses a cursor (`SCAN`) instead.
- Offset paging shifts when a key is added or deleted between pages: a key can
  be skipped or seen twice. A cursor based on the last key returned would fix it.
- KEYS can list a key that expired but wasn't removed yet (by a read or the
  sweep).
- `limit` and `offset` aren't validated; a negative value counts from the end
  of the list.
- MGET and get-or-set read through `get_cache`, so they can use up the refresh
  flag without telling the client. Then nobody is told, and the key simply
  expires as it would without refresh-ahead. The same happens if the flagged
  client never refreshes.
- `refresh_threshold` isn't validated (e.g. 1.5 or a negative number).

---

## 4. Concurrency Handling

**The problem:** FastAPI runs `def` routes in a thread pool, so several
requests can run inside the store at the same time. Two PUTs that both read
`memory_used = 108` and both write `108 + 54` leave it at 162 instead of 216.
From then on the memory limit is wrong. The same kind of race exists in every
structure that is updated in more than one step (the cache dictionary, the LFU
shelves, the TTL heap, the stats).

**Approach chosen:** one `threading.RLock` per store (`self.lock`). The whole
body of every public `CacheStore` method runs inside `with self.lock:`, so
only one request at a time changes or reads the data. The small helpers
(`evict_until_fits`, `entry_size`, `lru`, `ttl`) are only called from methods
that already hold the lock, so they don't take it themselves.

**Why `RLock` and not `Lock`:** methods call other methods. `set_many` calls
`put_cache`, `update_ttl` calls `get_cache`, `get_or_set` calls both. With a
plain `Lock`, `set_many` holds the lock, `put_cache` waits for it, and nobody
ever releases it: the server hangs. An `RLock` lets the thread that already
holds it take it again; other threads still wait.

**Why one lock and not one per namespace or per key:**
- Simple, and impossible to take in the wrong order, so it can't deadlock.
- An operation touches several structures together (the keys, `memory_used`,
  the LFU shelves, the heap, the stats), and they must change as one step.
- Every operation is short (O(1) or O(log n)), so requests wait very little.
- Because of the GIL, separate locks would add little parallelism for
  in-memory Python code.

**What it gives:**
- No lost updates: `memory_used` always matches the real total.
- MSET and get-or-set are atomic: another request never sees half a batch, and
  two get-or-set calls for the same missing key store only one value.

**The background sweep:** `run_cleanup` runs on the event loop and calls
`clean_cache`, which takes the same lock. So the sweep can't run in the middle
of a request.

**Testing:** 8 threads run 500 random operations each (PUT, GET, DELETE, MSET)
on the same namespace. The test checks that no thread failed, that
`memory_used` equals the sum of the entries' sizes, and that it is under the
limit. The test makes Python switch threads very often
(`sys.setswitchinterval`); with the lock removed it failed 10 runs out of 10.
Without that setting it passed even with no lock, because Python switches
threads too rarely for the race to appear.

**Known limitations:**
- One lock for everything: requests to different namespaces wait for each
  other too. Per-namespace locks would help if this ever showed up as a
  bottleneck.
- The sweep holds the lock while it scans every key (O(n)), so all requests
  wait for it. It also runs on the event loop, so while it waits for the lock
  it blocks the loop. Sweeping in small batches, or in a thread, would fix both.
- The routes check `namespace in store.namespaces` before calling the store,
  outside the lock. If the namespace is deleted between the check and the
  call, the request fails with 500. Doing the check inside the store method
  would close the gap.
- The data is per process. Running with several workers would give each worker
  its own separate cache; the service must run with one worker.

---

## 5. One Thing I Would Do Differently With More Time

To fill in at the end.
