# TASK — btree-storage-engine

## Goal

Build and maintain a durable, on-disk **B+-tree key/value storage engine** with a
precisely documented binary page format, plus an **independent reader in a second
language** that proves the format is a stable cross-language contract.

This is a *long-horizon* task: the core engine is complete and fully tested, and
the format is frozen. Further work extends the engine (durability, concurrency,
space efficiency) **without breaking the on-disk format** that the TypeScript
reader depends on — or by versioning the format explicitly.

## Components

1. **Python engine** (`python/btreedb/`, `python -m pytest`)
   - Fixed-size pages over a single file; a pager/buffer with a page cache and a
     free list; `fsync` durability.
   - Slotted leaf and internal node serialization.
   - Insert with node split, delete with borrow/merge rebalance, point search,
     ordered iteration, and range scans.
   - A `KVStore` key→value API and a `cli` for `put/get/del/scan/stats/dump`.

2. **TypeScript reader** (`ts/src/`, `vitest`)
   - Opens the SAME file, parses the page format, supports point lookups and
     full ordered + range scans (read-only).
   - A `btreedb-inspect` CLI to dump/inspect a database file.
   - Tests open Python-produced `.db` fixtures and assert identical results.

## Acceptance criteria (all met)

- [x] Documented binary format: magic header, page size, slotted entries, leaf
      and internal layouts (see README "On-disk format specification").
- [x] Durable to a single file; survives close/reopen with full data intact.
- [x] Insert/search/delete with split and merge/rebalance.
- [x] Range scans / ordered iteration via the leaf chain.
- [x] `python -m pytest` → all pass (includes a 3000-op randomized model test).
- [x] TS reader opens Python-written files; `npm run typecheck` and `npm test`
      pass, with vitest asserting byte-identical keys/values vs a manifest.
- [x] Small `.db` fixtures committed under `fixtures/`.

## Extension tasks (for the "polished" long-horizon track)

These are intentionally open-ended follow-ups. Each must keep the TS reader green
(or bump a format version and teach the reader the new version).

### 1. Write-Ahead Log (WAL) + crash recovery
Add an append-only WAL: log page images (or logical ops) before mutating the main
file, with a checkpoint that folds the WAL into the file and truncates it. On open,
replay any committed-but-uncheckpointed records. Add a fault-injection test that
kills the process mid-write and asserts the database recovers to the last committed
transaction. Reserve a `flags` bit in the meta page for "WAL present".

### 2. MVCC / snapshot reads
Introduce copy-on-write pages and a small version map so a reader sees a consistent
snapshot while a writer proceeds. The TS reader becomes a snapshot reader at a given
root. Add a `root_history` ring in a reserved meta region and expose
`BTreeReader.openAt(version)`.

### 3. Page compression
Add optional per-page compression (e.g. LZ4-style) gated by a `flags` bit, with the
uncompressed length stored in the header. The Python engine compresses on write; the
TS reader decompresses on read. Keep an uncompressed fast-path for small pages.

### 4. Overflow pages for large values
Today a value must fit (with its key) inside one page. Add overflow-page chaining for
values larger than a threshold: the leaf cell stores a length + first overflow page
index, and a chain of pages holds the bytes. Both engine and reader must follow the
chain.

### 5. Bulk-load / range-delete
A bottom-up bulk loader that builds a balanced tree from sorted input far faster than
repeated inserts (**DONE** — see `python/btreedb/bulk.py`, `KVStore.bulk_load`, and
the `bulkloaded.db` fixture the TS reader verifies), and an efficient
`delete_range(start, end)` (still open).

### 6. Secondary index demo
Build a tiny relational-ish demo on top: a primary store plus a secondary B+-tree
index mapping an attribute → primary keys, kept consistent on writes.

## Definition of done for any extension
- New/changed behavior covered by Python tests **and**, where it touches the file
  format, by a TS reader test against a fresh Python-written fixture.
- `python -m pytest`, `npm run typecheck`, and `npm test` all green.
- README format spec updated to match exactly; format-version bumped if the layout
  changed incompatibly.
