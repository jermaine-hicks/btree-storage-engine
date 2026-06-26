"""Generate the sample .db fixtures consumed by the TypeScript reader tests.

Run from the repo root::

    python python/tools/gen_fixtures.py

It writes deterministic database files into ``fixtures/`` plus a JSON manifest
describing the expected contents, so the TS tests can assert exact equality
without re-deriving the data.
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # python/

from btreedb.store import KVStore  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(HERE))
FIXTURES = os.path.join(ROOT, "fixtures")


def _write(
    name: str,
    page_size: int,
    pairs: list[tuple[str, str]],
    deletes: list[str] | None = None,
    bulk: bool = False,
) -> dict:
    path = os.path.join(FIXTURES, name)
    if os.path.exists(path):
        os.remove(path)
    with KVStore.open(path, page_size=page_size) as db:
        if bulk:
            db.bulk_load(sorted(pairs))
        else:
            for k, v in pairs:
                db.put(k, v)
        for k in deletes or []:
            db.delete(k)
    # compute the live model after deletes
    model = dict(pairs)
    for k in deletes or []:
        model.pop(k, None)
    return {
        "file": name,
        "page_size": page_size,
        "count": len(model),
        "entries": [[k, model[k]] for k in sorted(model)],
    }


def main() -> int:
    os.makedirs(FIXTURES, exist_ok=True)
    manifests = []

    # 1) tiny: single leaf, a handful of keys.
    manifests.append(_write(
        "small.db",
        page_size=4096,
        pairs=[("apple", "1"), ("banana", "2"), ("cherry", "3"), ("date", "4")],
    ))

    # 2) multi-level: small pages force many splits -> internal nodes.
    big_pairs = [(f"key{i:05d}", f"value-number-{i}") for i in range(500)]
    manifests.append(_write("multilevel.db", page_size=256, pairs=big_pairs))

    # 3) deletes: insert then delete to exercise merges and the free list.
    del_pairs = [(f"k{i:04d}", f"v{i}") for i in range(300)]
    deletes = [f"k{i:04d}" for i in range(300) if i % 2 == 0]
    manifests.append(_write("withdeletes.db", page_size=256, pairs=del_pairs, deletes=deletes))

    # 4) bulk-loaded: a balanced, near-full tree built bottom-up.
    bulk_pairs = [(f"id{i:06d}", f"row-{i}") for i in range(1000)]
    manifests.append(_write("bulkloaded.db", page_size=512, pairs=bulk_pairs, bulk=True))

    manifest_path = os.path.join(FIXTURES, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifests, f, indent=2)
        f.write("\n")

    for m in manifests:
        print(f"wrote {m['file']:16s} page_size={m['page_size']:5d} count={m['count']}")
    print(f"wrote manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
