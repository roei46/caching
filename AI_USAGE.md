# AI Tool Usage

## Tools I Used

- **Claude Code** (Claude Opus), in the terminal, for the whole project. I wrote
  most of the code myself, step by step. I used Claude to explain concepts that
  were new to me in Python and backend (I come from iOS), to plan each
  milestone, and to check my code: after each step it ran mypy (strict), ruff,
  the tests and real HTTP calls, and reported what failed. Some parts it wrote
  when I asked (the lock in every store method, some of the tests, parts of the
  docs), and I reviewed them.

## What Helped Most

**1. Showing why MSET can't be a loop of PUTs.** My first idea for MSET was to
call `put_cache` for each key. Before I wrote it, Claude ran that idea with LFU
and room for 3 keys: saving `a` evicted an old key, and then saving `b`
evicted `a` itself, because a new key has 0 reads and is the first LFU victim.
The MSET "succeeded" but `a` was gone. That led to the design in DECISIONS.md:
check the whole batch first, evict once for all of it, and only then store.
There is now a test for it, and it fails if MSET is changed back to a loop.

**2. Checking that the tests really test something.** For the new tests, Claude
replaced the real code with a broken version for a moment (MSET as a loop,
KEYS without sorting, refresh-ahead without `refresh_pending`, the store
without a lock) and confirmed that the matching test fails. That's how we
found the concurrency problem below.

## What I Had to Fix

**1. A concurrency test that passed without the lock.** The first version of
the threaded test (8 threads doing PUT/GET/DELETE/MSET on one namespace)
passed every time, so it looked like proof that the lock works. When the lock
was removed, it **still passed**, 10 out of 10 runs: Python switches threads
too rarely for the race to show up in a short test. A green test was hiding
the fact that it couldn't fail. The fix was to make the test switch threads
very often (`sys.setswitchinterval(1e-6)`); now it fails 10 out of 10 runs
without the lock and passes with it.

**2. Outdated FastAPI advice for the background cleanup.** Claude first gave me
the `FastAPI(lifespan=...)` pattern with `@asynccontextmanager` for the
cleanup task. It worked, but FastAPI 0.166 (the version in this project)
marks that parameter as the old way and recommends lifespan dependencies,
and the docs page Claude had checked said so too. I switched to
`FastAPI(dependencies=[Depends(lifespan, scope="lifespan")])`.

**3. A wrong type claim.** Claude said `self.cache.get(namespace, {})` was fine
as a default. mypy strict failed with `Need type annotation`, because an empty
`{}` has no type. The fix was `OrderedDict()`, the same type the namespace's
data already uses.

**4. A wrong reason in the paging explanation.** Claude said that without
sorting, KEYS pages could show a key twice or miss one when keys are read
between pages. Checking it showed that reads (LRU's `move_to_end`) can only
make a key be **missed**. A key seen twice comes from something else: keys
added or deleted between pages shift the positions, which sorting doesn't fix. Both are now in
DECISIONS.md, each with its real cause.

## What AI Struggled With

- **Explaining at the right level.** Explanations were often too long, or
  skipped the "why", or jumped ahead to the next part before I finished the
  current one. I had to set explicit rules for it (one step at a time, the goal
  before the code, answer only what was asked).
- **Stale details.** It sometimes gave line numbers from an earlier version of
  a file, and once didn't notice that a new route function had the same name
  as an existing one until mypy failed. It had to re-read the files before
  every answer.
- **Assumptions about the spec.** Where the PDF gives no URL or behavior (KEYS,
  bulk operations, `max_keys`, refresh-ahead), it sometimes presented one
  option as the obvious answer. Those choices are mine, and they're written
  down with the reasons in DECISIONS.md.
