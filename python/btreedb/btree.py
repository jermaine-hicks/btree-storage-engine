"""The B+-tree: insert with split, delete with merge/rebalance, search, scans.

The tree is built on the :class:`Pager` and the leaf/internal node wrappers. All
keys and values are raw ``bytes`` and ordered by Python's native byte ordering
(which is unsigned lexicographic). The :class:`KVStore` in ``store.py`` wraps
this with a friendlier ``str``/``bytes`` API.

Algorithm notes
---------------
* Insertion descends to a leaf, inserts, and splits bottom-up. A split returns a
  ``(separator_key, new_right_page)`` pair to the parent, which inserts the
  separator and may itself split. If the root splits, a new root is created and
  ``tree_height`` grows.
* Deletion descends to a leaf, removes the key, then rebalances bottom-up: if a
  node falls below the minimum fill it borrows from a sibling or merges. The
  parent's separator keys are updated/removed accordingly. If the root internal
  node drops to a single child, the tree shrinks.

Because nodes are slotted and variable-length, "minimum fill" is expressed in
terms of byte occupancy (a node is *underfull* when used payload bytes fall
below ``MERGE_THRESHOLD`` of capacity), not a fixed key count.
"""

from __future__ import annotations

from typing import Iterator, List, Optional, Tuple

from . import format as fmt
from .node import InternalNode, LeafNode
from .pager import Pager

# A node is considered underfull when its payload uses less than this fraction
# of the available payload capacity. Two underfull siblings always fit together.
MERGE_THRESHOLD = 0.40


class BTree:
    def __init__(self, pager: Pager):
        self.pager = pager
        if pager.root_page_index == fmt.NO_PAGE:
            self._init_empty_root()

    # ------------------------------------------------------------- bootstrap

    def _init_empty_root(self) -> None:
        root_idx = self.pager.allocate_page()
        page = self.pager.get_page(root_idx)
        LeafNode.init(page)
        self.pager.mark_dirty(root_idx)
        self.pager.root_page_index = root_idx
        self.pager.tree_height = 1

    def _payload_capacity_leaf(self) -> int:
        return self.pager.page_size - fmt.PAGE_HEADER_SIZE

    def _payload_capacity_internal(self) -> int:
        return self.pager.page_size - fmt.INTERNAL_SLOTS_OFF

    # ---------------------------------------------------------------- lookup

    def _page_type(self, idx: int) -> int:
        return self.pager.get_page(idx)[fmt.PH_TYPE_OFF]

    def search(self, key: bytes) -> Optional[bytes]:
        idx = self.pager.root_page_index
        while self._page_type(idx) == fmt.PAGE_TYPE_INTERNAL:
            node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
            ci = node.child_index_for(key)
            idx = node.child_at(ci)
        leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
        return leaf.get(key)

    def _find_leaf(self, key: bytes) -> List[int]:
        """Return the path of page indices from root to the target leaf."""
        path = [self.pager.root_page_index]
        idx = self.pager.root_page_index
        while self._page_type(idx) == fmt.PAGE_TYPE_INTERNAL:
            node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
            ci = node.child_index_for(key)
            idx = node.child_at(ci)
            path.append(idx)
        return path

    # ---------------------------------------------------------------- insert

    def insert(self, key: bytes, value: bytes) -> None:
        existed = self.search(key) is not None
        split = self._insert_into(self.pager.root_page_index, key, value)
        if split is not None:
            sep_key, right_idx = split
            old_root = self.pager.root_page_index
            new_root_idx = self.pager.allocate_page()
            new_root = InternalNode(self.pager.get_page(new_root_idx), self.pager.page_size)
            InternalNode.init(self.pager.get_page(new_root_idx))
            new_root.set(old_root, [(sep_key, right_idx)])
            self.pager.mark_dirty(new_root_idx)
            self.pager.root_page_index = new_root_idx
            self.pager.tree_height += 1
        if not existed:
            self.pager.key_count += 1

    def _insert_into(self, idx: int, key: bytes, value: bytes) -> Optional[Tuple[bytes, int]]:
        if self._page_type(idx) == fmt.PAGE_TYPE_LEAF:
            return self._insert_leaf(idx, key, value)
        node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
        ci = node.child_index_for(key)
        child_idx = node.child_at(ci)
        split = self._insert_into(child_idx, key, value)
        if split is None:
            return None
        sep_key, right_idx = split
        # refetch (child split may have allocated pages but node page is stable)
        node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
        if node.fits(sep_key):
            node.insert_separator(sep_key, right_idx)
            self.pager.mark_dirty(idx)
            return None
        return self._split_internal(idx, sep_key, right_idx)

    def _insert_leaf(self, idx: int, key: bytes, value: bytes) -> Optional[Tuple[bytes, int]]:
        leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
        _, found = leaf.find_index(key)
        if found:
            # overwrite: build the prospective item list and check it fits.
            items = leaf.items()
            li, _ = leaf.find_index(key)
            items[li] = (key, value)
            if self._items_fit_leaf(items):
                leaf.set_items(items)
                self.pager.mark_dirty(idx)
                return None
            # overwrite makes it overflow -> fall through to split path
            return self._split_leaf(idx, items)
        if leaf.fits(key, value):
            leaf.insert(key, value)
            self.pager.mark_dirty(idx)
            return None
        items = leaf.items()
        # insert sorted
        lo, _ = leaf.find_index(key)
        items.insert(lo, (key, value))
        return self._split_leaf(idx, items)

    def _items_fit_leaf(self, items: List[Tuple[bytes, bytes]]) -> int:
        used = sum(4 + len(k) + len(v) + fmt.SLOT_SIZE for k, v in items)
        return used <= self._payload_capacity_leaf()

    def _split_leaf(self, idx: int, items: List[Tuple[bytes, bytes]]) -> Tuple[bytes, int]:
        # choose split so both halves fit
        mid = len(items) // 2
        if mid == 0:
            mid = 1
        left_items = items[:mid]
        right_items = items[mid:]

        leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
        old_next = leaf.next_leaf

        right_idx = self.pager.allocate_page()
        right_page = self.pager.get_page(right_idx)
        LeafNode.init(right_page)
        right = LeafNode(right_page, self.pager.page_size)
        right.set_items(right_items)
        right.next_leaf = old_next
        self.pager.mark_dirty(right_idx)

        leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
        leaf.set_items(left_items)
        leaf.next_leaf = right_idx
        self.pager.mark_dirty(idx)

        sep_key = right_items[0][0]
        return sep_key, right_idx

    def _split_internal(self, idx: int, new_key: bytes, new_child: int) -> Tuple[bytes, int]:
        node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
        first, seps = node.entries()
        # add the new separator in sorted order
        pos = 0
        while pos < len(seps) and seps[pos][0] < new_key:
            pos += 1
        seps.insert(pos, (new_key, new_child))

        # children list = [first] + [child for _, child in seps]
        children = [first] + [c for _, c in seps]
        keys = [k for k, _ in seps]

        mid = len(keys) // 2
        promote_key = keys[mid]
        left_keys = keys[:mid]
        right_keys = keys[mid + 1 :]
        left_children = children[: mid + 1]
        right_children = children[mid + 1 :]

        left_seps = list(zip(left_keys, left_children[1:]))
        right_seps = list(zip(right_keys, right_children[1:]))

        node.set(left_children[0], left_seps)
        self.pager.mark_dirty(idx)

        right_idx = self.pager.allocate_page()
        InternalNode.init(self.pager.get_page(right_idx))
        right = InternalNode(self.pager.get_page(right_idx), self.pager.page_size)
        right.set(right_children[0], right_seps)
        self.pager.mark_dirty(right_idx)

        return promote_key, right_idx

    # ---------------------------------------------------------------- delete

    def delete(self, key: bytes) -> bool:
        if self.search(key) is None:
            return False
        self._delete_from(self.pager.root_page_index, key)
        # shrink root if internal with a single child
        root_idx = self.pager.root_page_index
        if self._page_type(root_idx) == fmt.PAGE_TYPE_INTERNAL:
            root = InternalNode(self.pager.get_page(root_idx), self.pager.page_size)
            if root.cell_count == 0:
                only_child = root.first_child
                self.pager.free_page(root_idx)
                self.pager.root_page_index = only_child
                self.pager.tree_height -= 1
        self.pager.key_count -= 1
        return True

    def _is_underfull_leaf(self, leaf: LeafNode) -> bool:
        used = self._payload_capacity_leaf() - leaf.free_space()
        return used < MERGE_THRESHOLD * self._payload_capacity_leaf()

    def _is_underfull_internal(self, node: InternalNode) -> bool:
        if node.cell_count == 0:
            return True
        used = self._payload_capacity_internal() - node.free_space()
        return used < MERGE_THRESHOLD * self._payload_capacity_internal()

    def _delete_from(self, idx: int, key: bytes) -> None:
        if self._page_type(idx) == fmt.PAGE_TYPE_LEAF:
            leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
            leaf.delete(key)
            self.pager.mark_dirty(idx)
            return
        node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
        ci = node.child_index_for(key)
        child_idx = node.child_at(ci)
        self._delete_from(child_idx, key)
        self._rebalance_child(idx, ci)

    def _rebalance_child(self, parent_idx: int, ci: int) -> None:
        parent = InternalNode(self.pager.get_page(parent_idx), self.pager.page_size)
        child_idx = parent.child_at(ci)
        child_is_leaf = self._page_type(child_idx) == fmt.PAGE_TYPE_LEAF

        if child_is_leaf:
            child = LeafNode(self.pager.get_page(child_idx), self.pager.page_size)
            if not self._is_underfull_leaf(child):
                return
            self._rebalance_leaf(parent_idx, ci)
        else:
            child = InternalNode(self.pager.get_page(child_idx), self.pager.page_size)
            if not self._is_underfull_internal(child):
                return
            self._rebalance_internal(parent_idx, ci)

    # --- leaf rebalance

    def _rebalance_leaf(self, parent_idx: int, ci: int) -> None:
        parent = InternalNode(self.pager.get_page(parent_idx), self.pager.page_size)
        child_idx = parent.child_at(ci)
        child = LeafNode(self.pager.get_page(child_idx), self.pager.page_size)

        # try borrow from left sibling
        if ci > 0:
            left_idx = parent.child_at(ci - 1)
            left = LeafNode(self.pager.get_page(left_idx), self.pager.page_size)
            if not self._is_underfull_leaf(left) and left.cell_count > 1:
                litems = left.items()
                moved = litems.pop()
                citems = child.items()
                citems.insert(0, moved)
                left.set_items(litems)
                child.set_items(citems)
                self._set_parent_key(parent_idx, ci - 1, citems[0][0])
                self.pager.mark_dirty(left_idx)
                self.pager.mark_dirty(child_idx)
                return

        # try borrow from right sibling
        if ci < parent.cell_count:
            right_idx = parent.child_at(ci + 1)
            right = LeafNode(self.pager.get_page(right_idx), self.pager.page_size)
            if not self._is_underfull_leaf(right) and right.cell_count > 1:
                ritems = right.items()
                moved = ritems.pop(0)
                citems = child.items()
                citems.append(moved)
                right.set_items(ritems)
                child.set_items(citems)
                self._set_parent_key(parent_idx, ci, ritems[0][0])
                self.pager.mark_dirty(right_idx)
                self.pager.mark_dirty(child_idx)
                return

        # merge with a sibling
        if ci > 0:
            self._merge_leaves(parent_idx, ci - 1)
        elif ci < parent.cell_count:
            self._merge_leaves(parent_idx, ci)

    def _merge_leaves(self, parent_idx: int, left_ci: int) -> None:
        """Merge child[left_ci] and child[left_ci+1] into the left one."""
        parent = InternalNode(self.pager.get_page(parent_idx), self.pager.page_size)
        left_idx = parent.child_at(left_ci)
        right_idx = parent.child_at(left_ci + 1)
        left = LeafNode(self.pager.get_page(left_idx), self.pager.page_size)
        right = LeafNode(self.pager.get_page(right_idx), self.pager.page_size)

        merged = left.items() + right.items()
        left.set_items(merged)
        left.next_leaf = right.next_leaf
        self.pager.mark_dirty(left_idx)
        self.pager.free_page(right_idx)

        # remove separator left_ci from parent
        self._remove_parent_separator(parent_idx, left_ci)

    # --- internal rebalance

    def _rebalance_internal(self, parent_idx: int, ci: int) -> None:
        parent = InternalNode(self.pager.get_page(parent_idx), self.pager.page_size)
        child_idx = parent.child_at(ci)
        child = InternalNode(self.pager.get_page(child_idx), self.pager.page_size)

        # borrow from left
        if ci > 0:
            left_idx = parent.child_at(ci - 1)
            left = InternalNode(self.pager.get_page(left_idx), self.pager.page_size)
            if left.cell_count > 1 and not self._is_underfull_internal(left):
                lfirst, lseps = left.entries()
                cfirst, cseps = child.entries()
                sep_key = parent.key_at(ci - 1)
                moved_key, moved_child = lseps.pop()
                # the old first child of `left`'s last sep becomes... we move
                # the last child of left over to child's front.
                new_left_last_child = moved_child
                # child gains: sep_key as first separator with old child.first
                cseps.insert(0, (sep_key, cfirst))
                cfirst = new_left_last_child
                child.set(cfirst, cseps)
                left.set(lfirst, lseps)
                self._set_parent_key(parent_idx, ci - 1, moved_key)
                self.pager.mark_dirty(left_idx)
                self.pager.mark_dirty(child_idx)
                return

        # borrow from right
        if ci < parent.cell_count:
            right_idx = parent.child_at(ci + 1)
            right = InternalNode(self.pager.get_page(right_idx), self.pager.page_size)
            if right.cell_count > 1 and not self._is_underfull_internal(right):
                rfirst, rseps = right.entries()
                cfirst, cseps = child.entries()
                sep_key = parent.key_at(ci)
                cseps.append((sep_key, rfirst))
                moved_key, moved_child = rseps.pop(0)
                rfirst = moved_child
                child.set(cfirst, cseps)
                right.set(rfirst, rseps)
                self._set_parent_key(parent_idx, ci, moved_key)
                self.pager.mark_dirty(right_idx)
                self.pager.mark_dirty(child_idx)
                return

        # merge
        if ci > 0:
            self._merge_internals(parent_idx, ci - 1)
        elif ci < parent.cell_count:
            self._merge_internals(parent_idx, ci)

    def _merge_internals(self, parent_idx: int, left_ci: int) -> None:
        parent = InternalNode(self.pager.get_page(parent_idx), self.pager.page_size)
        left_idx = parent.child_at(left_ci)
        right_idx = parent.child_at(left_ci + 1)
        sep_key = parent.key_at(left_ci)
        left = InternalNode(self.pager.get_page(left_idx), self.pager.page_size)
        right = InternalNode(self.pager.get_page(right_idx), self.pager.page_size)

        lfirst, lseps = left.entries()
        rfirst, rseps = right.entries()
        # pull down the separator: it sits between left's last child and right's first
        merged_seps = lseps + [(sep_key, rfirst)] + rseps
        left.set(lfirst, merged_seps)
        self.pager.mark_dirty(left_idx)
        self.pager.free_page(right_idx)

        self._remove_parent_separator(parent_idx, left_ci)

    # --- parent helpers

    def _set_parent_key(self, parent_idx: int, sep_index: int, new_key: bytes) -> None:
        parent = InternalNode(self.pager.get_page(parent_idx), self.pager.page_size)
        first, seps = parent.entries()
        _, child = seps[sep_index]
        seps[sep_index] = (new_key, child)
        parent.set(first, seps)
        self.pager.mark_dirty(parent_idx)

    def _remove_parent_separator(self, parent_idx: int, sep_index: int) -> None:
        parent = InternalNode(self.pager.get_page(parent_idx), self.pager.page_size)
        first, seps = parent.entries()
        del seps[sep_index]
        parent.set(first, seps)
        self.pager.mark_dirty(parent_idx)

    # ----------------------------------------------------------------- scans

    def _leftmost_leaf(self) -> int:
        idx = self.pager.root_page_index
        while self._page_type(idx) == fmt.PAGE_TYPE_INTERNAL:
            node = InternalNode(self.pager.get_page(idx), self.pager.page_size)
            idx = node.first_child
        return idx

    def items(self) -> Iterator[Tuple[bytes, bytes]]:
        """Full ordered iteration via the leaf next-pointer chain."""
        idx = self._leftmost_leaf()
        while idx != fmt.NO_PAGE:
            leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
            for k, v in leaf.items():
                yield k, v
            idx = leaf.next_leaf

    def range(self, start: Optional[bytes] = None, end: Optional[bytes] = None) -> Iterator[Tuple[bytes, bytes]]:
        """Ordered scan over keys in ``[start, end)``. ``None`` is unbounded."""
        if start is None:
            idx = self._leftmost_leaf()
        else:
            path = self._find_leaf(start)
            idx = path[-1]
        while idx != fmt.NO_PAGE:
            leaf = LeafNode(self.pager.get_page(idx), self.pager.page_size)
            for k, v in leaf.items():
                if start is not None and k < start:
                    continue
                if end is not None and k >= end:
                    return
                yield k, v
            idx = leaf.next_leaf

    # --------------------------------------------------------------- helpers

    def __len__(self) -> int:
        return self.pager.key_count
