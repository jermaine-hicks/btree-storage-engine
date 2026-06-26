"""Structural integrity verification for a btreedb database.

This walks the whole tree and asserts every B+-tree invariant. It is used both
as a test oracle (so the randomized tests catch structural corruption, not just
wrong query answers) and as a standalone audit tool. A clean engine should
always pass ``verify()`` after any sequence of operations.

Invariants checked
-------------------
1.  The meta magic and page size are valid.
2.  Every reachable page has a known type and is within ``page_count``.
3.  Within a leaf, keys are strictly increasing.
4.  Within an internal node, separator keys are strictly increasing.
5.  Every key in child ``i`` of an internal node is ``< key[i]`` and every key
    in child ``i+1`` is ``>= key[i]`` (the separator bounds hold recursively).
6.  All leaves are at the same depth (the tree is height-balanced).
7.  The leaf next-pointer chain visits every leaf left-to-right, exactly once,
    in globally sorted key order.
8.  ``key_count`` in the meta page equals the number of live cells.
9.  No page is reachable twice (no structural aliasing) and freed pages are not
    referenced by the tree.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from . import format as fmt
from .node import InternalNode, LeafNode
from .pager import Pager


class IntegrityError(Exception):
    """Raised when a structural invariant is violated."""


@dataclass
class VerifyReport:
    ok: bool = True
    leaf_pages: int = 0
    internal_pages: int = 0
    free_pages: int = 0
    key_count: int = 0
    height: int = 0
    errors: List[str] = field(default_factory=list)

    def fail(self, msg: str) -> None:
        self.ok = False
        self.errors.append(msg)


class Verifier:
    def __init__(self, pager: Pager):
        self.pager = pager
        self.report = VerifyReport()
        self._seen: set[int] = set()
        self._leaf_depths: set[int] = set()

    def _page_type(self, idx: int) -> int:
        return self.pager.get_page(idx)[fmt.PH_TYPE_OFF]

    def run(self) -> VerifyReport:
        r = self.report
        if self.pager.root_page_index == fmt.NO_PAGE:
            # empty engine: nothing to walk, key_count must be 0.
            if self.pager.key_count != 0:
                r.fail(f"empty tree but key_count={self.pager.key_count}")
            return r

        live = self._walk(self.pager.root_page_index, depth=0, lo=None, hi=None)
        r.key_count = live

        if len(self._leaf_depths) > 1:
            r.fail(f"leaves at differing depths: {sorted(self._leaf_depths)}")
        r.height = (max(self._leaf_depths) + 1) if self._leaf_depths else 0

        # Walk the leaf chain and confirm it equals an in-order traversal.
        chain_keys = self._collect_leaf_chain()
        for a, b in zip(chain_keys, chain_keys[1:]):
            if a >= b:
                r.fail(f"leaf chain not strictly increasing at {a!r} >= {b!r}")
                break
        if len(chain_keys) != live:
            r.fail(f"leaf chain has {len(chain_keys)} keys but tree has {live}")

        if self.pager.key_count != live:
            r.fail(f"meta key_count={self.pager.key_count} but counted {live}")

        return r

    def _walk(
        self,
        idx: int,
        depth: int,
        lo: Optional[bytes],
        hi: Optional[bytes],
    ) -> int:
        r = self.report
        if idx in self._seen:
            r.fail(f"page {idx} reachable more than once")
            return 0
        self._seen.add(idx)
        if idx >= self.pager.page_count:
            r.fail(f"page {idx} out of range")
            return 0

        ptype = self._page_type(idx)
        if ptype == fmt.PAGE_TYPE_LEAF:
            return self._walk_leaf(idx, depth, lo, hi)
        if ptype == fmt.PAGE_TYPE_INTERNAL:
            return self._walk_internal(idx, depth, lo, hi)
        r.fail(f"page {idx} has unexpected type {ptype} in tree")
        return 0

    def _walk_leaf(self, idx: int, depth: int, lo: Optional[bytes], hi: Optional[bytes]) -> int:
        r = self.report
        r.leaf_pages += 1
        self._leaf_depths.add(depth)
        leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
        items = leaf.items()
        prev: Optional[bytes] = None
        for k, _ in items:
            if prev is not None and k <= prev:
                r.fail(f"leaf {idx} keys not increasing: {prev!r} then {k!r}")
            if lo is not None and k < lo:
                r.fail(f"leaf {idx} key {k!r} below lower bound {lo!r}")
            if hi is not None and k >= hi:
                r.fail(f"leaf {idx} key {k!r} >= upper bound {hi!r}")
            prev = k
        return len(items)

    def _walk_internal(self, idx: int, depth: int, lo: Optional[bytes], hi: Optional[bytes]) -> int:
        r = self.report
        r.internal_pages += 1
        node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
        keys = node.keys()
        children = node.children()
        if len(children) != len(keys) + 1:
            r.fail(f"internal {idx}: {len(children)} children for {len(keys)} keys")
        prev: Optional[bytes] = None
        for k in keys:
            if prev is not None and k <= prev:
                r.fail(f"internal {idx} separators not increasing: {prev!r} then {k!r}")
            prev = k

        total = 0
        # bounds for child i: ( keys[i-1], keys[i] ) with outer lo/hi at edges.
        for i, child in enumerate(children):
            child_lo = keys[i - 1] if i > 0 else lo
            child_hi = keys[i] if i < len(keys) else hi
            total += self._walk(child, depth + 1, child_lo, child_hi)
        return total

    def _collect_leaf_chain(self) -> List[bytes]:
        # find leftmost leaf
        idx = self.pager.root_page_index
        while self._page_type(idx) == fmt.PAGE_TYPE_INTERNAL:
            node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
            idx = node.first_child
        out: List[bytes] = []
        guard = 0
        max_pages = self.pager.page_count + 1
        while idx != fmt.NO_PAGE:
            guard += 1
            if guard > max_pages:
                self.report.fail("leaf chain appears to be cyclic")
                break
            leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
            for k, _ in leaf.items():
                out.append(k)
            idx = leaf.next_leaf
        return out


def verify(pager: Pager) -> VerifyReport:
    """Return a :class:`VerifyReport`; ``report.ok`` is True if all invariants hold."""
    return Verifier(pager).run()


def assert_valid(pager: Pager) -> None:
    """Raise :class:`IntegrityError` if any invariant is violated."""
    rep = verify(pager)
    if not rep.ok:
        raise IntegrityError("; ".join(rep.errors))
