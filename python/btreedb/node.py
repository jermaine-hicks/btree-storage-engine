"""Node serialization and in-page operations for leaf and internal pages.

The classes here wrap a raw page ``bytearray`` and provide structured access to
the slotted cell layout described in :mod:`btreedb.format`. They are
deliberately stateless beyond the buffer they wrap: every mutation rewrites the
relevant region of the buffer so the page stays a faithful on-disk image. The
B+-tree layer decides *when* to split/merge; these classes provide the
primitives (insert cell, delete cell, fits?, split point, serialize children).
"""

from __future__ import annotations

from typing import List, Optional, Tuple

from . import format as fmt


# ---------------------------------------------------------------- leaf nodes


class LeafNode:
    """A slotted leaf page holding sorted (key, value) cells."""

    def __init__(self, page: bytearray, page_size: int):
        self.page = page
        self.page_size = page_size

    @staticmethod
    def init(page: bytearray) -> None:
        page[fmt.PH_TYPE_OFF] = fmt.PAGE_TYPE_LEAF
        page[fmt.PH_FLAGS_OFF] = 0
        page[fmt.PH_CELL_COUNT_OFF : fmt.PH_CELL_COUNT_OFF + 2] = fmt.u16(0)
        page[fmt.PH_NEXT_LEAF_OFF : fmt.PH_NEXT_LEAF_OFF + 4] = fmt.u32(fmt.NO_PAGE)

    # --- header accessors

    @property
    def cell_count(self) -> int:
        return fmt.read_u16(self.page, fmt.PH_CELL_COUNT_OFF)

    @cell_count.setter
    def cell_count(self, n: int) -> None:
        self.page[fmt.PH_CELL_COUNT_OFF : fmt.PH_CELL_COUNT_OFF + 2] = fmt.u16(n)

    @property
    def next_leaf(self) -> int:
        return fmt.read_u32(self.page, fmt.PH_NEXT_LEAF_OFF)

    @next_leaf.setter
    def next_leaf(self, idx: int) -> None:
        self.page[fmt.PH_NEXT_LEAF_OFF : fmt.PH_NEXT_LEAF_OFF + 4] = fmt.u32(idx)

    # --- slots

    def _slot_off(self, i: int) -> int:
        return fmt.PAGE_HEADER_SIZE + i * fmt.SLOT_SIZE

    def _cell_offset(self, i: int) -> int:
        return fmt.read_u16(self.page, self._slot_off(i))

    def _read_cell(self, off: int) -> Tuple[bytes, bytes]:
        klen = fmt.read_u16(self.page, off)
        vlen = fmt.read_u16(self.page, off + 2)
        kstart = off + 4
        key = bytes(self.page[kstart : kstart + klen])
        val = bytes(self.page[kstart + klen : kstart + klen + vlen])
        return key, val

    def key_at(self, i: int) -> bytes:
        return self._read_cell(self._cell_offset(i))[0]

    def items(self) -> List[Tuple[bytes, bytes]]:
        return [self._read_cell(self._cell_offset(i)) for i in range(self.cell_count)]

    # --- free space accounting

    def _content_start(self) -> int:
        """Lowest cell offset currently in use (cells grow down from page end)."""
        n = self.cell_count
        if n == 0:
            return self.page_size
        return min(self._cell_offset(i) for i in range(n))

    def free_space(self) -> int:
        slots_end = fmt.PAGE_HEADER_SIZE + self.cell_count * fmt.SLOT_SIZE
        return self._content_start() - slots_end

    def cell_size(self, key: bytes, value: bytes) -> int:
        return 4 + len(key) + len(value)

    def fits(self, key: bytes, value: bytes) -> bool:
        # need room for one more slot plus the cell.
        return self.free_space() >= fmt.SLOT_SIZE + self.cell_size(key, value)

    # --- lookup

    def find_index(self, key: bytes) -> Tuple[int, bool]:
        """Binary search. Return (index, found)."""
        lo, hi = 0, self.cell_count
        while lo < hi:
            mid = (lo + hi) // 2
            mk = self.key_at(mid)
            if mk < key:
                lo = mid + 1
            elif mk > key:
                hi = mid
            else:
                return mid, True
        return lo, False

    def get(self, key: bytes) -> Optional[bytes]:
        idx, found = self.find_index(key)
        if not found:
            return None
        return self._read_cell(self._cell_offset(idx))[1]

    # --- mutations (these compact the page on every change for simplicity)

    def insert(self, key: bytes, value: bytes) -> None:
        """Insert or overwrite key. Caller must have verified ``fits`` (after
        accounting for overwrite) or split first."""
        idx, found = self.find_index(key)
        items = self.items()
        if found:
            items[idx] = (key, value)
        else:
            items.insert(idx, (key, value))
        self._rewrite(items)

    def delete(self, key: bytes) -> bool:
        idx, found = self.find_index(key)
        if not found:
            return False
        items = self.items()
        del items[idx]
        self._rewrite(items)
        return True

    def _rewrite(self, items: List[Tuple[bytes, bytes]]) -> None:
        """Repack the page from a sorted item list, preserving header fields."""
        next_leaf = self.next_leaf
        # clear payload region
        for i in range(fmt.PAGE_HEADER_SIZE, self.page_size):
            self.page[i] = 0
        cursor = self.page_size
        slot_offsets: List[int] = []
        for key, value in items:
            size = self.cell_size(key, value)
            cursor -= size
            off = cursor
            self.page[off : off + 2] = fmt.u16(len(key))
            self.page[off + 2 : off + 4] = fmt.u16(len(value))
            self.page[off + 4 : off + 4 + len(key)] = key
            self.page[off + 4 + len(key) : off + 4 + len(key) + len(value)] = value
            slot_offsets.append(off)
        for i, off in enumerate(slot_offsets):
            so = self._slot_off(i)
            self.page[so : so + 2] = fmt.u16(off)
        self.cell_count = len(items)
        self.next_leaf = next_leaf

    def set_items(self, items: List[Tuple[bytes, bytes]]) -> None:
        self._rewrite(items)

    def split_point(self) -> int:
        """Return index that roughly halves the byte payload."""
        items = self.items()
        total = sum(self.cell_size(k, v) + fmt.SLOT_SIZE for k, v in items)
        half = total // 2
        acc = 0
        for i, (k, v) in enumerate(items):
            acc += self.cell_size(k, v) + fmt.SLOT_SIZE
            if acc >= half and i + 1 < len(items):
                return i + 1
        return max(1, len(items) // 2)


# ------------------------------------------------------------ internal nodes


class InternalNode:
    """An internal page: ``cell_count`` separator keys, ``cell_count+1`` children."""

    def __init__(self, page: bytearray, page_size: int):
        self.page = page
        self.page_size = page_size

    @staticmethod
    def init(page: bytearray) -> None:
        page[fmt.PH_TYPE_OFF] = fmt.PAGE_TYPE_INTERNAL
        page[fmt.PH_FLAGS_OFF] = 0
        page[fmt.PH_CELL_COUNT_OFF : fmt.PH_CELL_COUNT_OFF + 2] = fmt.u16(0)
        page[fmt.PH_NEXT_LEAF_OFF : fmt.PH_NEXT_LEAF_OFF + 4] = fmt.u32(fmt.NO_PAGE)

    @property
    def cell_count(self) -> int:
        return fmt.read_u16(self.page, fmt.PH_CELL_COUNT_OFF)

    @cell_count.setter
    def cell_count(self, n: int) -> None:
        self.page[fmt.PH_CELL_COUNT_OFF : fmt.PH_CELL_COUNT_OFF + 2] = fmt.u16(n)

    @property
    def first_child(self) -> int:
        return fmt.read_u32(self.page, fmt.INTERNAL_FIRST_CHILD_OFF)

    @first_child.setter
    def first_child(self, idx: int) -> None:
        self.page[fmt.INTERNAL_FIRST_CHILD_OFF : fmt.INTERNAL_FIRST_CHILD_OFF + 4] = fmt.u32(idx)

    def _slot_off(self, i: int) -> int:
        return fmt.INTERNAL_SLOTS_OFF + i * fmt.SLOT_SIZE

    def _cell_offset(self, i: int) -> int:
        return fmt.read_u16(self.page, self._slot_off(i))

    def _read_cell(self, off: int) -> Tuple[bytes, int]:
        klen = fmt.read_u16(self.page, off)
        child = fmt.read_u32(self.page, off + 2)
        kstart = off + 6
        key = bytes(self.page[kstart : kstart + klen])
        return key, child

    def key_at(self, i: int) -> bytes:
        return self._read_cell(self._cell_offset(i))[0]

    def child_at(self, i: int) -> int:
        """Child pointer i, where i in [0, cell_count]. 0 == first_child."""
        if i == 0:
            return self.first_child
        return self._read_cell(self._cell_offset(i - 1))[1]

    def keys(self) -> List[bytes]:
        return [self.key_at(i) for i in range(self.cell_count)]

    def children(self) -> List[int]:
        return [self.child_at(i) for i in range(self.cell_count + 1)]

    def entries(self) -> Tuple[int, List[Tuple[bytes, int]]]:
        """Return (first_child, [(sep_key, right_child), ...])."""
        seps = [self._read_cell(self._cell_offset(i)) for i in range(self.cell_count)]
        return self.first_child, seps

    def child_index_for(self, key: bytes) -> int:
        """Index of the child pointer to descend into for ``key``."""
        n = self.cell_count
        lo, hi = 0, n
        while lo < hi:
            mid = (lo + hi) // 2
            if self.key_at(mid) <= key:
                lo = mid + 1
            else:
                hi = mid
        return lo  # child pointer index in [0, n]

    # --- free space

    def _content_start(self) -> int:
        n = self.cell_count
        if n == 0:
            return self.page_size
        return min(self._cell_offset(i) for i in range(n))

    def free_space(self) -> int:
        slots_end = fmt.INTERNAL_SLOTS_OFF + self.cell_count * fmt.SLOT_SIZE
        return self._content_start() - slots_end

    def cell_size(self, key: bytes) -> int:
        return 6 + len(key)

    def fits(self, key: bytes) -> bool:
        return self.free_space() >= fmt.SLOT_SIZE + self.cell_size(key)

    # --- mutations

    def set(self, first_child: int, seps: List[Tuple[bytes, int]]) -> None:
        for i in range(fmt.PAGE_HEADER_SIZE, self.page_size):
            self.page[i] = 0
        self.first_child = first_child
        cursor = self.page_size
        slot_offsets: List[int] = []
        for key, child in seps:
            size = self.cell_size(key)
            cursor -= size
            off = cursor
            self.page[off : off + 2] = fmt.u16(len(key))
            self.page[off + 2 : off + 6] = fmt.u32(child)
            self.page[off + 6 : off + 6 + len(key)] = key
            slot_offsets.append(off)
        for i, off in enumerate(slot_offsets):
            so = self._slot_off(i)
            self.page[so : so + 2] = fmt.u16(off)
        self.cell_count = len(seps)

    def insert_separator(self, key: bytes, right_child: int) -> None:
        first, seps = self.entries()
        # find position
        pos = 0
        while pos < len(seps) and seps[pos][0] < key:
            pos += 1
        seps.insert(pos, (key, right_child))
        self.set(first, seps)
