"""Bottom-up bulk loader for building a balanced B+-tree from sorted input.

Repeated :meth:`BTree.insert` is O(n log n) and produces a tree that is only
~50-70% full after random insertion order. When you already have data in sorted
key order (a common case: importing a sorted export, rebuilding an index), a
bulk loader is dramatically faster and packs leaves close to full.

Algorithm
---------
1. Stream the sorted ``(key, value)`` pairs into freshly allocated leaf pages,
   filling each leaf until the next pair would not fit, then starting a new leaf
   and threading the previous leaf's ``next_leaf`` pointer to it.
2. Build the parent level: for each leaf after the first, emit a separator
   (its first key) pointing at it. Pack separators into internal pages the same
   way, recording the first key of each internal page to feed the level above.
3. Repeat level-by-level until a level has a single page — that page is the new
   root. Update the meta page (root, height, key_count).

The loader writes into the database via the normal :class:`Pager`, so the result
is a fully valid file that :func:`btreedb.verify.verify` accepts and that the
TypeScript reader can open.

The loader requires an *empty* tree (a freshly created store). It raises if the
store already contains keys, to avoid silently corrupting existing structure.
"""

from __future__ import annotations

from typing import Iterable, List, Tuple

from . import format as fmt
from .node import InternalNode, LeafNode
from .pager import Pager


class BulkLoadError(Exception):
    pass


def bulk_load(pager: Pager, sorted_pairs: Iterable[Tuple[bytes, bytes]]) -> None:
    """Build a balanced tree from already-sorted, de-duplicated pairs.

    ``sorted_pairs`` must be strictly increasing by key. Duplicate or unordered
    keys raise :class:`BulkLoadError`.
    """
    if pager.key_count != 0:
        raise BulkLoadError("bulk_load requires an empty store")

    leaf_cap = pager.page_size - fmt.PAGE_HEADER_SIZE

    # ---- level 0: pack leaves
    leaf_pages: List[int] = []
    leaf_first_keys: List[bytes] = []
    count = 0

    cur_idx = pager.allocate_page()
    LeafNode.init(pager.get_page(cur_idx))
    cur_items: List[Tuple[bytes, bytes]] = []
    cur_bytes = 0
    prev_key: bytes | None = None

    def flush_leaf(idx: int, items: List[Tuple[bytes, bytes]]) -> None:
        leaf = LeafNode(pager.get_page(idx), pager.page_size)
        leaf.set_items(items)
        pager.mark_dirty(idx)

    for key, value in sorted_pairs:
        if prev_key is not None and key <= prev_key:
            raise BulkLoadError(f"input not strictly increasing at {key!r}")
        prev_key = key
        cell = 4 + len(key) + len(value) + fmt.SLOT_SIZE
        if cell > leaf_cap:
            raise BulkLoadError(f"entry too large for a page: {len(key)+len(value)} bytes")
        if cur_items and cur_bytes + cell > leaf_cap:
            flush_leaf(cur_idx, cur_items)
            leaf_pages.append(cur_idx)
            leaf_first_keys.append(cur_items[0][0])
            new_idx = pager.allocate_page()
            LeafNode.init(pager.get_page(new_idx))
            # thread the chain
            prev_leaf = LeafNode(pager.get_page(cur_idx), pager.page_size)
            prev_leaf.next_leaf = new_idx
            pager.mark_dirty(cur_idx)
            cur_idx = new_idx
            cur_items = []
            cur_bytes = 0
        cur_items.append((key, value))
        cur_bytes += cell
        count += 1

    # flush the final (possibly only) leaf
    flush_leaf(cur_idx, cur_items)
    leaf_pages.append(cur_idx)
    leaf_first_keys.append(cur_items[0][0] if cur_items else b"")

    if count == 0:
        # empty input: leave a single empty leaf as root.
        pager.root_page_index = leaf_pages[0]
        pager.tree_height = 1
        pager.key_count = 0
        return

    # ---- build internal levels
    child_pages = leaf_pages
    child_first_keys = leaf_first_keys
    height = 1

    while len(child_pages) > 1:
        internal_cap = pager.page_size - fmt.INTERNAL_SLOTS_OFF
        parent_pages: List[int] = []
        parent_first_keys: List[bytes] = []

        i = 0
        n = len(child_pages)
        while i < n:
            first_child = child_pages[i]
            page_first_key = child_first_keys[i]
            seps: List[Tuple[bytes, int]] = []
            used = 0
            i += 1
            while i < n:
                sep_key = child_first_keys[i]
                sep_cost = (6 + len(sep_key)) + fmt.SLOT_SIZE
                if used + sep_cost > internal_cap:
                    break
                seps.append((sep_key, child_pages[i]))
                used += sep_cost
                i += 1
            idx = pager.allocate_page()
            InternalNode.init(pager.get_page(idx))
            node = InternalNode(pager.get_page(idx), pager.page_size)
            node.set(first_child, seps)
            pager.mark_dirty(idx)
            parent_pages.append(idx)
            parent_first_keys.append(page_first_key)

        child_pages = parent_pages
        child_first_keys = parent_first_keys
        height += 1

    pager.root_page_index = child_pages[0]
    pager.tree_height = height
    pager.key_count = count
