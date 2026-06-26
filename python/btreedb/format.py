"""On-disk binary format definitions for the B+-tree storage engine.

This module is the single source of truth for the file/page layout. Both the
Python engine and the TypeScript reader must agree on every constant and offset
defined here. The README mirrors this specification exactly.

File layout
-----------
A database file is a sequence of fixed-size pages. Page 0 is always the
*meta page* (a.k.a. the file header). Page indices start at 0 and address into
the file at ``page_index * PAGE_SIZE``.

Meta page (page 0) layout::

    offset  size  field
    0       6     magic  = b"BTRDB1"
    6       2     page_size (uint16, little-endian)
    8       4     root_page_index (uint32, le)
    12      4     page_count (uint32, le)   total pages allocated in file
    16      4     free_list_head (uint32, le)  0xFFFFFFFF == none
    20      4     key_count (uint32, le)    number of live key/value pairs
    24      1     tree_height (uint8)       0 == empty, 1 == root is leaf
    25      ...   reserved (zero filled)

Every non-meta page begins with a common page header::

    offset  size  field
    0       1     page_type (uint8)  1=leaf 2=internal 3=free
    1       1     flags (uint8)      reserved, currently 0
    2       2     cell_count (uint16, le)
    4       4     next_leaf (uint32, le)  leaf only; 0xFFFFFFFF == none
    8       ...   payload

Leaf page payload
-----------------
A slotted layout. Immediately after the 8-byte header is a slot array of
``cell_count`` uint16 little-endian offsets, each pointing at a cell located in
the same page. Cells are appended from the end of the page growing downward;
slots grow upward right after the header. A leaf cell is::

    uint16 key_len
    uint16 value_len
    key bytes (key_len)
    value bytes (value_len)

Slots are kept sorted by key so a binary search over slots yields ordered
iteration directly.

Internal page payload
----------------------
An internal node with ``cell_count`` separator keys has ``cell_count + 1``
child pointers. After the 8-byte header:

    uint32 child[0]                       (left-most child)
    then ``cell_count`` slot offsets (uint16 le) pointing at separator cells.

An internal cell is::

    uint16 key_len
    uint32 child_page          (child to the RIGHT of this separator key)
    key bytes (key_len)

So child[0] is stored inline right after the header, and child[i+1] lives in
the cell for separator key i. A search for ``k`` descends into child[0] if
``k < key[0]``, into ``child(key[i])`` if ``key[i] <= k < key[i+1]``, and into
``child(key[last])`` if ``k >= key[last]``.
"""

from __future__ import annotations

import struct

MAGIC = b"BTRDB1"
DEFAULT_PAGE_SIZE = 4096
MIN_PAGE_SIZE = 256
MAX_PAGE_SIZE = 65535

# Meta page field offsets.
META_MAGIC_OFF = 0
META_PAGE_SIZE_OFF = 6
META_ROOT_OFF = 8
META_PAGE_COUNT_OFF = 12
META_FREE_HEAD_OFF = 16
META_KEY_COUNT_OFF = 20
META_HEIGHT_OFF = 24

# Common page header.
PAGE_HEADER_SIZE = 8
PH_TYPE_OFF = 0
PH_FLAGS_OFF = 1
PH_CELL_COUNT_OFF = 2
PH_NEXT_LEAF_OFF = 4

# Page types.
PAGE_TYPE_LEAF = 1
PAGE_TYPE_INTERNAL = 2
PAGE_TYPE_FREE = 3

# Sentinel for "no page".
NO_PAGE = 0xFFFFFFFF

# Slot entry width (uint16).
SLOT_SIZE = 2

# Internal node: left-most child pointer stored right after the header.
INTERNAL_FIRST_CHILD_OFF = PAGE_HEADER_SIZE
INTERNAL_SLOTS_OFF = PAGE_HEADER_SIZE + 4


def u16(value: int) -> bytes:
    return struct.pack("<H", value)


def u32(value: int) -> bytes:
    return struct.pack("<I", value)


def u8(value: int) -> bytes:
    return struct.pack("<B", value)


def read_u16(buf: bytes, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def read_u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def read_u8(buf: bytes, off: int) -> int:
    return buf[off]
