"""High-level key→value store API over the B+-tree.

``KVStore`` is the public entry point most users want. It accepts ``str`` or
``bytes`` keys/values (strings are UTF-8 encoded), owns a :class:`Pager` and a
:class:`BTree`, and exposes a dict-like surface plus durability controls.
"""

from __future__ import annotations

from typing import Iterable, Iterator, Optional, Tuple, Union

from . import format as fmt
from .btree import BTree
from .bulk import bulk_load
from .pager import Pager
from .verify import VerifyReport, verify

KeyLike = Union[str, bytes]
ValueLike = Union[str, bytes]


def _to_bytes(x: KeyLike) -> bytes:
    if isinstance(x, bytes):
        return x
    if isinstance(x, str):
        return x.encode("utf-8")
    raise TypeError(f"expected str or bytes, got {type(x).__name__}")


class KVStore:
    def __init__(self, path: str, page_size: int = fmt.DEFAULT_PAGE_SIZE):
        self.pager = Pager(path, page_size=page_size)
        self.tree = BTree(self.pager)

    @classmethod
    def open(cls, path: str, page_size: int = fmt.DEFAULT_PAGE_SIZE) -> "KVStore":
        return cls(path, page_size=page_size)

    # ----------------------------------------------------------- operations

    def put(self, key: KeyLike, value: ValueLike) -> None:
        self.tree.insert(_to_bytes(key), _to_bytes(value))

    def get(self, key: KeyLike) -> Optional[bytes]:
        return self.tree.search(_to_bytes(key))

    def delete(self, key: KeyLike) -> bool:
        return self.tree.delete(_to_bytes(key))

    def contains(self, key: KeyLike) -> bool:
        return self.tree.search(_to_bytes(key)) is not None

    # --- batch helpers

    def put_many(self, pairs: Iterable[Tuple[KeyLike, ValueLike]]) -> int:
        """Insert/overwrite many pairs. Returns the number processed."""
        n = 0
        for k, v in pairs:
            self.tree.insert(_to_bytes(k), _to_bytes(v))
            n += 1
        return n

    def delete_many(self, keys: Iterable[KeyLike]) -> int:
        """Delete many keys. Returns the number actually removed."""
        removed = 0
        for k in keys:
            if self.tree.delete(_to_bytes(k)):
                removed += 1
        return removed

    def get_many(self, keys: Iterable[KeyLike]) -> dict[bytes, Optional[bytes]]:
        """Look up many keys at once, returning a key→value (or None) map."""
        out: dict[bytes, Optional[bytes]] = {}
        for k in keys:
            kb = _to_bytes(k)
            out[kb] = self.tree.search(kb)
        return out

    def bulk_load(self, sorted_pairs: Iterable[Tuple[KeyLike, ValueLike]]) -> None:
        """Build a balanced tree from already-sorted pairs. Requires an empty store.

        Much faster than repeated :meth:`put` and packs leaves near-full. Input
        must be strictly increasing by key.
        """
        bulk_load(self.pager, ((_to_bytes(k), _to_bytes(v)) for k, v in sorted_pairs))

    # --- integrity

    def verify(self) -> VerifyReport:
        """Walk the tree and check every structural invariant."""
        return verify(self.pager)

    # --- dict sugar

    def __setitem__(self, key: KeyLike, value: ValueLike) -> None:
        self.put(key, value)

    def __getitem__(self, key: KeyLike) -> bytes:
        v = self.get(key)
        if v is None:
            raise KeyError(key)
        return v

    def __delitem__(self, key: KeyLike) -> None:
        if not self.delete(key):
            raise KeyError(key)

    def __contains__(self, key: KeyLike) -> bool:
        return self.contains(key)

    def __len__(self) -> int:
        return self.pager.key_count

    # --- scans

    def items(self) -> Iterator[Tuple[bytes, bytes]]:
        return self.tree.items()

    def keys(self) -> Iterator[bytes]:
        for k, _ in self.tree.items():
            yield k

    def values(self) -> Iterator[bytes]:
        for _, v in self.tree.items():
            yield v

    def range(self, start: Optional[KeyLike] = None, end: Optional[KeyLike] = None) -> Iterator[Tuple[bytes, bytes]]:
        s = _to_bytes(start) if start is not None else None
        e = _to_bytes(end) if end is not None else None
        return self.tree.range(s, e)

    # --- durability / lifecycle

    def flush(self) -> None:
        self.pager.flush()

    def close(self) -> None:
        self.pager.close()

    def __enter__(self) -> "KVStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
