"""Pager / buffer manager over a single database file.

The pager owns the file handle, the meta page, and a simple in-memory page
cache. Pages are fixed-size ``bytearray`` buffers. Higher layers (the node
serializers and the B+-tree) read and mutate these buffers and mark them dirty;
the pager is responsible for durability.

A small free-list (a singly linked list threaded through freed pages) lets the
tree recycle pages produced by node merges.
"""

from __future__ import annotations

import os
from typing import Dict, Optional

from . import format as fmt


class Pager:
    """Fixed-size page access over one file, with a write-back cache."""

    def __init__(self, path: str, page_size: int = fmt.DEFAULT_PAGE_SIZE):
        self.path = path
        self._cache: Dict[int, bytearray] = {}
        self._dirty: set[int] = set()

        is_new = not os.path.exists(path) or os.path.getsize(path) == 0
        # Open read/write, create if missing. Binary, unbuffered-ish.
        flags = os.O_RDWR | os.O_CREAT
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        fd = os.open(path, flags, 0o644)
        self._fd = fd

        if is_new:
            if not (fmt.MIN_PAGE_SIZE <= page_size <= fmt.MAX_PAGE_SIZE):
                raise ValueError(f"page_size out of range: {page_size}")
            self.page_size = page_size
            self.root_page_index = fmt.NO_PAGE
            self.page_count = 1  # the meta page itself
            self.free_list_head = fmt.NO_PAGE
            self.key_count = 0
            self.tree_height = 0
            # Materialize an empty meta page and flush.
            self._write_meta()
            os.fsync(self._fd)
        else:
            self._load_meta()

    # ------------------------------------------------------------------ meta

    def _load_meta(self) -> None:
        header = self._raw_read(0, fmt.DEFAULT_PAGE_SIZE)
        if header[: len(fmt.MAGIC)] != fmt.MAGIC:
            raise ValueError("bad magic: not a btreedb file")
        self.page_size = fmt.read_u16(header, fmt.META_PAGE_SIZE_OFF)
        # Re-read exactly one page now that we know the size.
        meta = self._raw_read(0, self.page_size)
        self.root_page_index = fmt.read_u32(meta, fmt.META_ROOT_OFF)
        self.page_count = fmt.read_u32(meta, fmt.META_PAGE_COUNT_OFF)
        self.free_list_head = fmt.read_u32(meta, fmt.META_FREE_HEAD_OFF)
        self.key_count = fmt.read_u32(meta, fmt.META_KEY_COUNT_OFF)
        self.tree_height = fmt.read_u8(meta, fmt.META_HEIGHT_OFF)

    def _meta_bytes(self) -> bytes:
        buf = bytearray(self.page_size)
        buf[0 : len(fmt.MAGIC)] = fmt.MAGIC
        buf[fmt.META_PAGE_SIZE_OFF : fmt.META_PAGE_SIZE_OFF + 2] = fmt.u16(self.page_size)
        buf[fmt.META_ROOT_OFF : fmt.META_ROOT_OFF + 4] = fmt.u32(self.root_page_index)
        buf[fmt.META_PAGE_COUNT_OFF : fmt.META_PAGE_COUNT_OFF + 4] = fmt.u32(self.page_count)
        buf[fmt.META_FREE_HEAD_OFF : fmt.META_FREE_HEAD_OFF + 4] = fmt.u32(self.free_list_head)
        buf[fmt.META_KEY_COUNT_OFF : fmt.META_KEY_COUNT_OFF + 4] = fmt.u32(self.key_count)
        buf[fmt.META_HEIGHT_OFF] = self.tree_height & 0xFF
        return bytes(buf)

    def _write_meta(self) -> None:
        self._raw_write(0, self._meta_bytes())

    # --------------------------------------------------------------- raw I/O

    def _raw_read(self, page_index: int, size: int) -> bytearray:
        os.lseek(self._fd, page_index * size, os.SEEK_SET)
        data = os.read(self._fd, size)
        if len(data) < size:
            data = data + b"\x00" * (size - len(data))
        return bytearray(data)

    def _raw_write(self, page_index: int, data: bytes) -> None:
        if len(data) != self.page_size:
            raise ValueError("page write not page-sized")
        os.lseek(self._fd, page_index * self.page_size, os.SEEK_SET)
        os.write(self._fd, data)

    # ----------------------------------------------------------- page access

    def get_page(self, page_index: int) -> bytearray:
        """Return the cached mutable buffer for ``page_index``."""
        if page_index in self._cache:
            return self._cache[page_index]
        if page_index >= self.page_count:
            raise IndexError(f"page {page_index} out of range (count={self.page_count})")
        buf = self._raw_read(page_index, self.page_size)
        self._cache[page_index] = buf
        return buf

    def mark_dirty(self, page_index: int) -> None:
        self._dirty.add(page_index)

    def allocate_page(self) -> int:
        """Return the index of a fresh, zeroed page, reusing the free list."""
        if self.free_list_head != fmt.NO_PAGE:
            idx = self.free_list_head
            page = self.get_page(idx)
            # next free page pointer lives at the next_leaf header slot.
            self.free_list_head = fmt.read_u32(page, fmt.PH_NEXT_LEAF_OFF)
            # zero it out
            zeroed = bytearray(self.page_size)
            self._cache[idx] = zeroed
            self.mark_dirty(idx)
            return idx
        idx = self.page_count
        self.page_count += 1
        self._cache[idx] = bytearray(self.page_size)
        self.mark_dirty(idx)
        return idx

    def free_page(self, page_index: int) -> None:
        """Return a page to the free list."""
        page = bytearray(self.page_size)
        page[fmt.PH_TYPE_OFF] = fmt.PAGE_TYPE_FREE
        page[fmt.PH_NEXT_LEAF_OFF : fmt.PH_NEXT_LEAF_OFF + 4] = fmt.u32(self.free_list_head)
        self._cache[page_index] = page
        self.free_list_head = page_index
        self.mark_dirty(page_index)

    # ------------------------------------------------------------ durability

    def flush(self) -> None:
        for idx in sorted(self._dirty):
            self._raw_write(idx, bytes(self._cache[idx]))
        self._dirty.clear()
        self._write_meta()
        os.fsync(self._fd)

    def close(self) -> None:
        self.flush()
        os.close(self._fd)

    def __enter__(self) -> "Pager":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            self.close()
        else:
            os.close(self._fd)
