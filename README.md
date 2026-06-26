# btree-storage-engine

A polyglot, on-disk **B+-tree storage engine**. The primary engine is written in
**Python 3.10**; an independent **TypeScript / Node 22** reader opens the *same*
binary file and returns identical results, proving the file format is a stable,
language-neutral contract.

```
┌──────────────────────────┐         writes          ┌──────────────────────┐
│ Python engine (btreedb)  │ ──────────────────────▶ │   data.db (one file) │
│ pager • nodes • B+-tree  │                         │  fixed-size pages    │
│ insert/split del/merge   │ ◀────────────────────── │  documented format   │
└──────────────────────────┘         reads           └──────────┬───────────┘
                                                                 │ reads (read-only)
                                                      ┌──────────▼───────────┐
                                                      │ TS reader (Node 22)  │
                                                      │ point get • scans    │
                                                      │ range • CLI inspect  │
                                                      └──────────────────────┘
```

## Components

### Python engine — `python/btreedb/`
A complete read/write storage engine:

| Module        | Responsibility |
|---------------|----------------|
| `format.py`   | Single source of truth for the binary layout (magic, offsets, types). |
| `pager.py`    | File handle, meta page, page cache, page allocation + a free list, `fsync` durability. |
| `node.py`     | Slotted leaf/internal node serialization and in-page operations. |
| `btree.py`    | Insert with bottom-up split, delete with borrow/merge rebalancing, search, ordered iteration, range scans. |
| `bulk.py`     | Bottom-up bulk loader: build a balanced, near-full tree from sorted input. |
| `verify.py`   | Structural integrity verifier (ordering, separator bounds, balance, leaf chain). |
| `store.py`    | `KVStore` — the dict-like public API over the tree (incl. batch + `bulk_load` + `verify`). |
| `cli.py`      | `put` / `get` / `del` / `scan` / `stats` / `dump` / `verify`. |

```python
from btreedb import KVStore

with KVStore.open("data.db") as db:
    db.put("alpha", "1")
    db.put("beta", "2")
    db.get("alpha")               # b"1"
    list(db.range("a", "b"))      # ordered scan, half-open [start, end)
    db.delete("alpha")
    db.verify().ok                # structural integrity check

# fast path for sorted input — builds a balanced, near-full tree:
with KVStore.open("idx.db") as db:
    db.bulk_load(sorted(pairs))
```

### TypeScript reader — `ts/src/`
A **read-only** reader of the identical file format:

| Module       | Responsibility |
|--------------|----------------|
| `format.ts`  | TS mirror of the format constants/offsets. |
| `reader.ts`  | `BTreeReader` — parses the meta page, walks the tree: `get`, `entries`, `range`, `describePages`. |
| `verify.ts`  | `verifyFile` / `verifyBuffer` — independent structural verifier (mirror of `verify.py`). |
| `cli.ts`     | `btreedb-inspect` — `stats` / `get` / `scan` / `dump` / `verify`. |

```ts
import { BTreeReader } from "btreedb-reader";

const r = BTreeReader.open("data.db");
r.get("alpha");                      // Buffer | null
[...r.range("a", "b")];              // ordered [start, end)
r.toStringEntries();                 // [["alpha","1"], ...]
```

### Interop
The Python engine writes the fixtures in `fixtures/` (`small.db`,
`multilevel.db`, `withdeletes.db`, `bulkloaded.db`) plus a `manifest.json` of
expected contents. The vitest suite opens those exact files and asserts the TS
reader returns byte-identical keys and values in the same order — cross-language
proof. The Python suite also has an interop test (`test_interop.py`) that drives
the built TS CLI as a subprocess and checks both engines agree on stats,
lookups, full scans, and structural verification.

Regenerate fixtures with:
```
python python/tools/gen_fixtures.py
```

---

## On-disk format specification

All integers are **little-endian**. A file is a sequence of fixed-size pages;
page `i` lives at byte offset `i * page_size`. **Page 0 is the meta page.**

### Meta page (page 0)

| Offset | Size | Field            | Notes |
|-------:|-----:|------------------|-------|
| 0      | 6    | `magic`          | ASCII `BTRDB1` |
| 6      | 2    | `page_size`      | uint16 |
| 8      | 4    | `root_page_index`| uint32; `0xFFFFFFFF` if empty |
| 12     | 4    | `page_count`     | uint32; total pages allocated |
| 16     | 4    | `free_list_head` | uint32; `0xFFFFFFFF` if none |
| 20     | 4    | `key_count`      | uint32; live key/value pairs |
| 24     | 1    | `tree_height`    | uint8; 0 empty, 1 root-is-leaf |
| 25     | …    | reserved         | zero-filled |

### Common page header (every non-meta page)

| Offset | Size | Field        | Notes |
|-------:|-----:|--------------|-------|
| 0      | 1    | `page_type`  | 1=leaf, 2=internal, 3=free |
| 1      | 1    | `flags`      | reserved (0) |
| 2      | 2    | `cell_count` | uint16 |
| 4      | 4    | `next_leaf`  | uint32; leaf only; `0xFFFFFFFF` if none. (Reused as the free-list "next" pointer on free pages.) |
| 8      | …    | payload      | |

### Leaf page payload (slotted)

After the 8-byte header comes a **slot array** of `cell_count` uint16 offsets,
kept **sorted by key**. Cells are packed from the end of the page growing
downward. Each leaf cell:

```
uint16 key_len
uint16 value_len
key   bytes[key_len]
value bytes[value_len]
```

Because slots are key-sorted, a binary search over slots gives O(log n) lookup
and ordered iteration directly. Leaves are singly linked via `next_leaf` for
fast full/range scans.

### Internal page payload

After the 8-byte header:

```
uint32 child[0]                  # left-most child (offset 8)
uint16 slot[0..cell_count-1]     # offsets to separator cells (offset 12)
```

An internal node with `cell_count` separator keys has `cell_count + 1` children.
`child[0]` is stored inline; every other child is the right-child stored in its
separator cell:

```
uint16 key_len
uint32 child_page                # child to the RIGHT of this separator
key    bytes[key_len]
```

Descent rule for key `k`: go to `child[0]` if `k < key[0]`; to the child of
`key[i]` if `key[i] <= k < key[i+1]`; to the child of `key[last]` if
`k >= key[last]`.

### Ordering
Keys are compared as **unsigned byte strings** (lexicographic). Python uses
native `bytes` comparison; TypeScript uses `Buffer.compare` — these agree.

### Durability
`Pager.flush()` writes every dirty page then the meta page and calls `fsync`.
The meta page is written last so a crash mid-flush leaves the previous
consistent root reachable (the engine favors a simple flush-on-close model;
see `TASK.md` for the WAL extension).

---

## Building & testing

### Python
```
cd python
python -m pytest          # 47 tests (includes a 3000-op randomized model test)
```

### TypeScript
```
cd ts
npm install
npm run typecheck
npm test                  # 38 tests, incl. reading Python-written fixtures
npm run build
```

> Build the TS side (`npm run build`) before running the full Python suite if you
> want the cross-language interop test to run rather than skip.
```

## Repository layout
```
btree-storage-engine/
├── python/
│   ├── btreedb/          # the engine package
│   ├── tools/            # gen_fixtures.py
│   └── tests/            # pytest suite
├── ts/
│   ├── src/              # reader + CLI
│   └── test/             # vitest suite (reads fixtures/)
├── fixtures/             # committed .db files + manifest.json
├── README.md
└── TASK.md
```
