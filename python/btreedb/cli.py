"""A small command-line tool for the Python engine.

Usage::

    python -m btreedb.cli put data.db key value
    python -m btreedb.cli get data.db key
    python -m btreedb.cli del data.db key
    python -m btreedb.cli scan data.db [--start S] [--end E]
    python -m btreedb.cli dump data.db        # page-level structural dump
    python -m btreedb.cli stats data.db
"""

from __future__ import annotations

import argparse
import sys

from . import format as fmt
from .node import InternalNode, LeafNode
from .store import KVStore
from .verify import verify


def _cmd_put(args) -> int:
    with KVStore.open(args.db) as db:
        db.put(args.key, args.value)
    print(f"OK put {args.key!r}")
    return 0


def _cmd_get(args) -> int:
    with KVStore.open(args.db) as db:
        v = db.get(args.key)
    if v is None:
        print("(not found)", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(v)
    sys.stdout.write("\n")
    return 0


def _cmd_del(args) -> int:
    with KVStore.open(args.db) as db:
        ok = db.delete(args.key)
    print("OK" if ok else "(not found)")
    return 0 if ok else 1


def _cmd_scan(args) -> int:
    with KVStore.open(args.db) as db:
        for k, v in db.range(args.start, args.end):
            try:
                ks, vs = k.decode("utf-8"), v.decode("utf-8")
            except UnicodeDecodeError:
                ks, vs = k.hex(), v.hex()
            print(f"{ks}\t{vs}")
    return 0


def _cmd_stats(args) -> int:
    db = KVStore.open(args.db)
    p = db.pager
    print(f"path:        {p.path}")
    print(f"page_size:   {p.page_size}")
    print(f"page_count:  {p.page_count}")
    print(f"root_page:   {p.root_page_index}")
    print(f"tree_height: {p.tree_height}")
    print(f"key_count:   {p.key_count}")
    print(f"free_head:   {p.free_list_head}")
    db.close()
    return 0


def _cmd_dump(args) -> int:
    db = KVStore.open(args.db)
    p = db.pager
    print(f"== {args.db} | page_size={p.page_size} root={p.root_page_index} "
          f"height={p.tree_height} keys={p.key_count} ==")
    for idx in range(p.page_count):
        page = p.get_page(idx)
        ptype = page[fmt.PH_TYPE_OFF] if idx > 0 else 0
        if idx == 0:
            print(f"[page 0] META")
        elif ptype == fmt.PAGE_TYPE_LEAF:
            leaf = LeafNode(page, p.page_size)
            ks = ", ".join(k.decode("utf-8", "replace") for k, _ in leaf.items())
            print(f"[page {idx}] LEAF  cells={leaf.cell_count} next={leaf.next_leaf} keys=[{ks}]")
        elif ptype == fmt.PAGE_TYPE_INTERNAL:
            node = InternalNode(page, p.page_size)
            ks = ", ".join(k.decode("utf-8", "replace") for k in node.keys())
            ch = ", ".join(str(c) for c in node.children())
            print(f"[page {idx}] INTERNAL keys=[{ks}] children=[{ch}]")
        elif ptype == fmt.PAGE_TYPE_FREE:
            print(f"[page {idx}] FREE")
        else:
            print(f"[page {idx}] UNKNOWN type={ptype}")
    db.close()
    return 0


def _cmd_verify(args) -> int:
    db = KVStore.open(args.db)
    rep = verify(db.pager)
    db.close()
    print(f"ok:        {rep.ok}")
    print(f"leaves:    {rep.leaf_pages}")
    print(f"internals: {rep.internal_pages}")
    print(f"height:    {rep.height}")
    print(f"keys:      {rep.key_count}")
    for e in rep.errors:
        print(f"  ERROR: {e}", file=sys.stderr)
    return 0 if rep.ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="btreedb", description="B+-tree store CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("put"); sp.add_argument("db"); sp.add_argument("key"); sp.add_argument("value"); sp.set_defaults(func=_cmd_put)
    sp = sub.add_parser("get"); sp.add_argument("db"); sp.add_argument("key"); sp.set_defaults(func=_cmd_get)
    sp = sub.add_parser("del"); sp.add_argument("db"); sp.add_argument("key"); sp.set_defaults(func=_cmd_del)
    sp = sub.add_parser("scan"); sp.add_argument("db"); sp.add_argument("--start"); sp.add_argument("--end"); sp.set_defaults(func=_cmd_scan)
    sp = sub.add_parser("stats"); sp.add_argument("db"); sp.set_defaults(func=_cmd_stats)
    sp = sub.add_parser("dump"); sp.add_argument("db"); sp.set_defaults(func=_cmd_dump)
    sp = sub.add_parser("verify"); sp.add_argument("db"); sp.set_defaults(func=_cmd_verify)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
